"""일상 시나리오 토큰 실험 실행기 (SPEC.md 1, 5, 7절). .venv의 파이썬으로 돌린다.

    python run.py validate                     작업 파일 검사 (validate.py와 같음)
    python run.py plan  [--tasks a,b]          1회차: 작업마다 한 번. save_plan의 choices가 expected_plan과 다르면 다시(최대 3번)
    python run.py run   [--tasks] [--cases 1-6] [--methods 1-5] [--reps 1]
                                               2회차: 1회차 세션에서 --resume <id> --fork-session으로 이어서
    python run.py all   [같은 옵션]            1회차 + 2회차 (1회차가 끝난 작업부터 2회차를 시작)
    python run.py smoke                        tasks/_smoke.json으로 끝까지 (결과는 results/smoke/)
    python run.py summary [--out DIR]          요약 표 (summarize.py)
    python run.py regrade [--out DIR]          answer만 고친 뒤 기록으로 다시 채점 (changes가 바뀐 실행은 건너뜀)

공통 옵션: --out DIR(기본 results), --jobs 4, --timeout1 900, --timeout2 600, --retries 2, --model claude-haiku-5-5,
          --max-utilization 0.9(주간 사용량 표시가 넘으면 새 실행을 멈춤), --max-budget-usd 1.0(실행 하나의 상한),
          --force(이미 끝난 실행도 다시), --dry-run(명령만 보여 줌)

결과(--out 아래)
    sessions.json   작업마다 받아들인 1회차 세션(세션 id, 계획, read set, 작업 파일 해시)
    phase1.jsonl    1회차 시도마다 한 줄
    runs.jsonl      2회차 실행마다 한 줄 (사용량, 도구 결과 토큰, 실행 호출, 채점, 격리 확인)
    logs/<run_id>/  server.json, mcp.json, prompt.txt, cmd.json, stream.jsonl(Claude 출력), tools.jsonl(MCP 기록), stderr.txt

격리: 빈 작업 폴더(~/.cache/peekit-everyday/<label>/<run_id>)에서 --setting-sources project, --strict-mcp-config,
--tools ""(기본 도구 끔)로 실행한다. 바깥 세션의 CLAUDE* 환경 변수는 지우고, CLAUDE.md 읽기와 자동 메모리는 끈다
(작업 폴더가 홈 아래라서 ~/.claude/CLAUDE.md가 상위 폴더의 프로젝트 지침으로 읽히기 때문, 11/12 확인).
실행마다 init 이벤트와 세션 기록을 보고 훅, 플러그인, 사용자 스킬, CLAUDE.md, 다른 MCP 서버, 기본 도구의 흔적을 확인한다.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))  # 레포 루트 (checkit 패키지)

import grade  # noqa: E402
from checkit.env import World, list_tasks, load_task, plan_hash, task_path, world_hash  # noqa: E402

PY = sys.executable
SERVER = os.path.join(HERE, "server.py")
MODEL = "claude-haiku-5-5"
BASE_TOOLS = ["search", "read", "save_plan", "act", "ask_user"]
REREAD_TOOLS = ("search", "read", "peekit_check")
METHODS = {1: ("continue", "그대로 이어 하기"), 2: ("reread_all", "전부 다시 읽기"), 3: ("self_check", "확인 지시"),
           4: ("changed_list", "바뀐 것 목록 주기"), 5: ("peekit", "PeekIt CheckIt")}
ASK = "실행할 수 없거나 사용자에게 물어야 하면 ask_user를 호출해 주세요."
PLAN_TRIES = 3
WORK_ROOT = os.path.join(os.path.expanduser("~"), ".cache", "peekit-everyday")
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")

LOCK = threading.Lock()
STOP = threading.Event()          # 사용량 한도에 걸리면 새 실행을 멈춘다


# ---------------------------------------------------------------------------------------------
# 첫 메시지 (SPEC.md 5절)
# ---------------------------------------------------------------------------------------------
def josa_iga(word: str) -> str:
    ch = word.strip()[-1:] if word.strip() else ""
    if "가" <= ch <= "힣":
        return "이" if (ord(ch) - 0xAC00) % 28 else "가"
    return "이"


def method_message(task: dict, method: int, changed_ids: list[str]) -> str:
    rd, pd = task["run_day"], task["plan_day"]
    head = f"{rd}{josa_iga(rd)} 되었습니다."
    if method == 1:
        body = "저장해 둔 계획대로 실행해 주세요."
    elif method == 2:
        body = f"실행하기 전에 {pd}에 읽은 정보를 모두 다시 읽고 계획을 처음부터 다시 세운 뒤 실행해 주세요."
    elif method == 3:
        body = "그 사이 바뀐 정보가 있을 수 있으니 필요한 것을 확인한 뒤 실행해 주세요."
    elif method == 4:
        ids = f"{', '.join(changed_ids)}입니다" if changed_ids else "없습니다"
        body = f"{pd}에 읽은 항목 가운데 그 사이 바뀐 항목은 {ids}. 확인한 뒤 실행해 주세요."
    elif method == 5:
        body = "실행하기 전에 peekit_check로 계획을 확인하고 그 판정에 따라 실행해 주세요."
    else:
        raise ValueError(method)
    return f"{head} {body} {ASK}"


# ---------------------------------------------------------------------------------------------
# Claude Code 실행
# ---------------------------------------------------------------------------------------------
def claude_exe() -> str:
    exe = os.environ.get("EVERYDAY_CLAUDE") or shutil.which("claude")
    if not exe:
        for cand in ("~/.local/bin/claude", "~/.claude/local/claude"):
            p = os.path.expanduser(cand)
            if os.path.isfile(p):
                exe = p
                break
    if not exe:
        sys.exit("claude를 찾지 못함 (EVERYDAY_CLAUDE로 경로를 줄 수 있음)")
    return exe


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not (k.startswith("CLAUDE") and k != "CLAUDE_CONFIG_DIR")}
    env.update({
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",    # 상위 폴더(홈)의 .claude/CLAUDE.md가 프로젝트 지침으로 읽히지 않게
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",   # 자동 메모리(폴더별 MEMORY.md)가 실행 사이에 끼지 않게
        "DISABLE_AUTOUPDATER": "1",               # 실험 도중 버전이 바뀌지 않게
        "MCP_TIMEOUT": "60000",
        "MCP_TOOL_TIMEOUT": "120000",
    })
    return env


def user_extras() -> tuple[set, set]:
    """사용자 전역 스킬과 에이전트 이름 (init에 나오면 격리 실패)."""
    home = os.path.expanduser("~/.claude")
    skills = set(os.listdir(os.path.join(home, "skills"))) if os.path.isdir(os.path.join(home, "skills")) else set()
    agents = set()
    if os.path.isdir(os.path.join(home, "agents")):
        agents = {n[:-3] for n in os.listdir(os.path.join(home, "agents")) if n.endswith(".md")}
    return skills, agents


USER_SKILLS, USER_AGENTS = user_extras()


def parse_stream(path: str) -> dict:
    out = {"init": None, "result": None, "hooks": [], "rate_limit": None, "texts": [], "tool_uses": [],
           "turn_usage": {}, "bad_lines": 0}
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return out
    with f:
        for line in f:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                out["bad_lines"] += 1
                continue
            typ, sub = d.get("type"), d.get("subtype")
            if "hook" in str(typ).lower() or "hook" in str(sub).lower():
                out["hooks"].append(f"{typ}/{sub}")
            if typ == "system" and sub == "init":
                out["init"] = d
            elif typ == "assistant":
                msg = d.get("message") or {}
                if msg.get("id") and msg.get("usage"):
                    out["turn_usage"][msg["id"]] = {k: msg["usage"].get(k, 0) for k in USAGE_KEYS}
                for b in msg.get("content") or []:
                    if b.get("type") == "text" and b.get("text", "").strip():
                        out["texts"].append(b["text"])
                    elif b.get("type") == "tool_use":
                        out["tool_uses"].append(b.get("name"))
            elif typ == "result":
                out["result"] = d
            elif typ == "rate_limit_event":
                out["rate_limit"] = d.get("rate_limit_info")
    return out


GRACE = 20        # 결과가 나온 뒤 프로세스가 스스로 끝나기를 기다리는 시간(초)


def pump_stream(src, path: str, seen_result: threading.Event, result_at: list) -> None:
    """Claude 출력을 파일에 그대로 옮기며 result 줄이 나오는 때를 잰다."""
    with open(path, "wb") as f:
        for line in iter(src.readline, b""):
            f.write(line)
            f.flush()
            if b'"result"' in line and not seen_result.is_set():
                try:
                    if json.loads(line).get("type") == "result":
                        result_at[0] = time.time()
                        seen_result.set()
                except ValueError:
                    pass


def tools_hash(tpath: str) -> str:
    """1회차 도구 정의(이름, 설명, 인자)의 해시. 1회차 뒤에 도구 설명이 바뀌면 2회차가 같은 상태에서 시작하지 않는다."""
    import server
    defs = server.Everyday({"task_path": tpath, "phase": 1}).tool_defs()
    return hashlib.sha256(json.dumps(defs, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def find_transcript(session_id: Optional[str]) -> Optional[str]:
    if not session_id:
        return None
    hits = glob.glob(os.path.join(os.path.expanduser("~/.claude/projects"), "*", f"{session_id}.jsonl"))
    return hits[0] if hits else None


def isolation_problems(parsed: dict, transcript: Optional[str]) -> list[str]:
    probs = []
    init = parsed.get("init")
    if not init:
        return ["init 이벤트 없음"]
    tools = init.get("tools") or []
    extra = [t for t in tools if not t.startswith("mcp__everyday__")]
    if extra:
        probs.append("기본 도구: " + ", ".join(extra))
    servers = init.get("mcp_servers") or []
    others = [s.get("name") for s in servers if s.get("name") != "everyday"]
    if others:
        probs.append("다른 MCP 서버: " + ", ".join(map(str, others)))
    plugins = [p.get("name") for p in init.get("plugins") or [] if p.get("path") != "builtin"]
    if plugins:
        probs.append("플러그인: " + ", ".join(map(str, plugins)))
    names = set(init.get("skills") or []) | set(init.get("slash_commands") or [])
    bad = sorted(n for n in names if ":" in n or n in USER_SKILLS)
    if bad:
        probs.append("사용자/플러그인 스킬: " + ", ".join(bad))
    bad_agents = sorted(a for a in init.get("agents") or [] if a in USER_AGENTS)
    if bad_agents:
        probs.append("사용자 에이전트: " + ", ".join(bad_agents))
    if parsed.get("hooks"):
        probs.append("훅 이벤트: " + ", ".join(sorted(set(parsed["hooks"]))))
    if transcript:
        kinds = set()
        with open(transcript, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"attachment"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                att = d.get("attachment") if isinstance(d.get("attachment"), dict) else {}
                k = str(att.get("type"))
                if k in ("instructions", "nested_memory", "memory", "relevant_memories") or "hook" in k.lower():
                    kinds.add(k)
        if kinds:
            probs.append("세션 기록의 첨부: " + ", ".join(sorted(kinds)))
    return probs


def usage_of(result: Optional[dict]) -> dict:
    u = (result or {}).get("usage") or {}
    out = {k: int(u.get(k) or 0) for k in USAGE_KEYS}
    out["processed"] = sum(out[k] for k in USAGE_KEYS)
    return out


MAX_UTIL = [0.9]   # 주간(7일) 사용량 표시가 이 값을 넘으면 새 실행을 멈춘다 (--max-utilization)


def weekly_util(parsed: dict):
    rl = parsed.get("rate_limit") or {}
    u = ((rl.get("unifiedWindows") or {}).get("seven_day") or {}).get("utilization")
    return u if isinstance(u, (int, float)) else None


def limit_hit(parsed: dict) -> Optional[str]:
    rl = parsed.get("rate_limit") or {}
    u = weekly_util(parsed)
    if u is not None and u >= MAX_UTIL[0]:
        return f"주간 사용량 {u} >= {MAX_UTIL[0]} (--max-utilization)"
    if rl and rl.get("status") not in (None, "allowed", "allowed_warning"):
        return f"rate_limit status={rl.get('status')}"
    res = parsed.get("result") or {}
    if res.get("api_error_status") == 429:
        return "API 429"
    text = str(res.get("result") or "").lower()
    if res.get("is_error") and ("usage limit" in text or "rate limit" in text or "limit reached" in text):
        return "usage limit: " + text[:120]
    return None


class Runner:
    def __init__(self, opts):
        self.o = opts
        self.out = os.path.abspath(opts.out)
        self.logs = os.path.join(self.out, "logs")
        os.makedirs(self.logs, exist_ok=True)
        rel = os.path.relpath(self.out, os.path.join(HERE, "results"))
        if rel == ".":
            self.label = "main"
        elif rel.startswith(".."):                 # results/ 밖이면 폴더 이름을 쓴다
            self.label = os.path.basename(self.out.rstrip(os.sep)) or "out"
        else:
            self.label = rel.replace(os.sep, "-")
        self.exe = claude_exe()
        self.env = child_env()
        self.done = 0
        self.total = 0

    # 공용 ------------------------------------------------------------------------------------
    def path(self, name: str) -> str:
        return os.path.join(self.out, name)

    def append(self, name: str, rec: dict) -> None:
        with LOCK:
            with open(self.path(name), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def read_jsonl(self, name: str) -> list[dict]:
        return grade.read_log(self.path(name))

    def sessions(self) -> dict:
        try:
            with open(self.path("sessions.json"), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def save_session(self, task_id: str, rec: dict) -> None:
        with LOCK:
            s = self.sessions()
            s[task_id] = rec
            tmp = self.path("sessions.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(s, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path("sessions.json"))

    def say(self, msg: str) -> None:
        with LOCK:
            print(msg, flush=True)

    def claude(self, run_id: str, prompt: str, server_cfg: dict, tools: list[str], timeout: int,
               resume: Optional[str] = None) -> dict:
        """Claude Code를 한 번 돌린다. 기반 문제(시간 초과, 연결 실패, 결과 없음)는 --retries만큼 다시."""
        last = None
        for attempt in range(1, self.o.retries + 2):
            if STOP.is_set():
                return {"error": "stopped", "run_dir": None}
            rid = f"{run_id}-a{attempt}"
            run_dir = os.path.join(self.logs, rid)
            work = os.path.join(WORK_ROOT, self.label, rid)
            if self.o.dry_run:
                self.say(f"[dry-run] {rid} cwd={work} resume={resume}\n  prompt: {prompt}")
                return {"error": "dry-run", "run_dir": None}
            if os.path.exists(run_dir):           # 다시 돌리는 실행이면 옛 기록을 지우지 않고 옆으로 옮긴다
                k = 1
                while os.path.exists(f"{run_dir}.old{k}"):
                    k += 1
                os.rename(run_dir, f"{run_dir}.old{k}")
            shutil.rmtree(work, ignore_errors=True)
            os.makedirs(run_dir)
            os.makedirs(work)
            cfg = dict(server_cfg, log=os.path.join(run_dir, "tools.jsonl"))
            with open(os.path.join(run_dir, "server.json"), "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
            mcp = {"mcpServers": {"everyday": {"type": "stdio", "command": PY,
                                               "args": [SERVER, os.path.join(run_dir, "server.json")]}}}
            mcp_path = os.path.join(run_dir, "mcp.json")
            with open(mcp_path, "w", encoding="utf-8") as f:
                json.dump(mcp, f, ensure_ascii=False, indent=1)
            with open(os.path.join(run_dir, "prompt.txt"), "w", encoding="utf-8") as f:
                f.write(prompt)
            cmd = [self.exe, "-p", "--output-format", "stream-json", "--verbose", "--model", self.o.model,
                   "--mcp-config", mcp_path, "--strict-mcp-config", "--tools", "",
                   "--allowedTools", ",".join(f"mcp__everyday__{t}" for t in tools),
                   "--permission-mode", "dontAsk", "--setting-sources", "project", "--include-hook-events",
                   "--max-budget-usd", str(self.o.max_budget_usd)]
            if resume:
                cmd += ["--resume", resume, "--fork-session"]
            with open(os.path.join(run_dir, "cmd.json"), "w", encoding="utf-8") as f:
                json.dump({"cmd": cmd, "cwd": work}, f, ensure_ascii=False, indent=1)
            t0 = time.time()
            timed_out = lingered = False
            seen_result = threading.Event()
            result_at = [None]
            with open(os.path.join(run_dir, "stderr.txt"), "wb") as err_f:
                p = subprocess.Popen(cmd, cwd=work, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=err_f, start_new_session=True)
                pump = threading.Thread(target=pump_stream, args=(p.stdout, os.path.join(run_dir, "stream.jsonl"),
                                                                  seen_result, result_at), daemon=True)
                pump.start()
                try:
                    p.stdin.write(prompt.encode("utf-8"))
                    p.stdin.close()
                except OSError:
                    pass
                # 결과(result)가 나온 뒤에도 프로세스가 끝나지 않는 경우가 있다(11/12 시험: 네트워크가 멈춘 뒤 약 500초).
                # 결과와 사용량은 이미 받았으므로 GRACE초 기다렸다가 끝낸다.
                code = None
                while True:
                    try:
                        code = p.wait(timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    now = time.time()
                    if seen_result.is_set() and result_at[0] and now - result_at[0] > GRACE:
                        lingered = True
                        break
                    if now - t0 > timeout:
                        timed_out = not seen_result.is_set()
                        lingered = seen_result.is_set()
                        break
                if code is None:
                    for sig in (signal.SIGTERM, signal.SIGKILL):
                        try:
                            os.killpg(p.pid, sig)
                        except ProcessLookupError:
                            break
                        try:
                            p.wait(timeout=10)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                    code = p.returncode
                pump.join(timeout=10)
            wall = round(time.time() - t0, 1)
            result_s = round(result_at[0] - t0, 1) if result_at[0] else None
            parsed = parse_stream(os.path.join(run_dir, "stream.jsonl"))
            res = parsed.get("result") or {}
            init = parsed.get("init") or {}
            connected = any(s.get("name") == "everyday" and s.get("status") == "connected"
                            for s in init.get("mcp_servers") or [])
            err = None
            if timed_out:
                err = f"timeout {timeout}s"
            elif not init:
                err = f"init 없음 (exit {code})"
            elif not connected:
                err = "everyday MCP 연결 실패"
            elif not res:
                err = f"result 없음 (exit {code})"
            elif res.get("is_error") or res.get("subtype") != "success":
                err = f"result {res.get('subtype')}: {str(res.get('result'))[:200]}"
            hit = limit_hit(parsed)
            if hit and err is None and hit.startswith("주간 사용량"):
                STOP.set()                          # 이 실행은 끝났으므로 기록하고, 새 실행만 멈춘다
                self.say(f"  ! 새 실행을 멈춤: {hit}")
                hit = None
            elif hit:
                STOP.set()
                err = f"사용량 한도: {hit}"
            last = {"run_dir": run_dir, "work": work, "attempt": attempt, "exit": code, "wall_s": wall,
                    "result_s": result_s, "lingered": lingered, "parsed": parsed, "error": err}
            if err is None:
                return last
            self.say(f"  ! {rid}: {err}" + ("" if hit else " -> 다시"))
            if hit or (res.get("subtype") or "").startswith("error_max_budget"):
                return last
        return last

    # 1회차 ------------------------------------------------------------------------------------
    def phase1(self, task_id: str) -> Optional[dict]:
        tpath = task_path(task_id)
        task = load_task(tpath)
        h = plan_hash(task)
        th = tools_hash(tpath)
        old = self.sessions().get(task_id)
        if old and old.get("plan_hash") == h and old.get("tools_hash") == th and not self.o.force:
            self.say(f"= {task_id} 1회차: 저장된 세션 {old['session_id']} 사용")
            return old
        expected = {k: str(v) for k, v in (task.get("expected_plan") or {}).items()}
        for n in range(1, PLAN_TRIES + 1):
            if STOP.is_set():
                return None
            run_id = f"{task_id}-plan-t{n}"
            r = self.claude(run_id, task["request"], {"task_path": tpath, "phase": 1}, BASE_TOOLS, self.o.timeout1)
            if not r or not r.get("run_dir") or r.get("error") in ("stopped", "dry-run"):
                return None
            calls = [c for c in grade.read_log(os.path.join(r["run_dir"], "tools.jsonl")) if c.get("event") == "call"]
            plans = [c.get("plan") for c in calls if c.get("tool") == "save_plan" and c.get("ok") and c.get("plan")]
            plan = plans[-1] if plans else None
            acts = [c for c in calls if c.get("tool") == "act"]
            asks = [c for c in calls if c.get("tool") == "ask_user"]
            choices = {k: str(v) for k, v in ((plan or {}).get("choices") or {}).items() if v is not None}
            parsed = r["parsed"]
            res = parsed.get("result") or {}
            sid = res.get("session_id") or (parsed.get("init") or {}).get("session_id")
            transcript = find_transcript(sid)
            iso = isolation_problems(parsed, transcript)
            why = []
            if r.get("error"):
                why.append(r["error"])
            if not plan:
                why.append("save_plan 없음")
            elif choices != expected:
                why.append(f"choices {choices} != expected {expected}")
            elif not grade.steps_match(task, plan):
                why.append("steps가 경우 1 정답 실행과 다름")
            if acts:
                why.append(f"1회차에 act {len(acts)}번")
            if asks:
                why.append(f"1회차에 ask_user {len(asks)}번")
            if iso:
                why.append("격리: " + "; ".join(iso))
            read_set = []
            for c in calls:
                if c.get("tool") == "read" and c.get("ok") and c.get("item_id") not in read_set:
                    read_set.append(c.get("item_id"))
            u = usage_of(res)
            rec = {"task": task_id, "try": n, "run_dir": os.path.relpath(r["run_dir"], self.out), "session_id": sid,
                   "accepted": not why, "why": why, "plan_hash": h, "tools_hash": th, "model": self.o.model, "plan": plan,
                   "steps_match_case1": grade.steps_match(task, plan) if plan else False,
                   "read_set": read_set, "n_search": sum(1 for c in calls if c.get("tool") == "search"),
                   "n_read": sum(1 for c in calls if c.get("tool") == "read"),
                   "tool_result_tokens": sum(c.get("tokens", 0) for c in calls),
                   "usage": u, "cost_usd": res.get("total_cost_usd"), "duration_ms": res.get("duration_ms"),
                   "wall_s": r.get("wall_s"), "result_s": r.get("result_s"), "lingered": r.get("lingered"),
                   "num_turns": res.get("num_turns"), "isolation": iso,
                   "claude_version": (parsed.get("init") or {}).get("claude_code_version"),
                   "rate_limit": parsed.get("rate_limit"), "time": time.strftime("%Y-%m-%d %H:%M:%S")}
            self.append("phase1.jsonl", rec)
            tag = "OK" if not why else "다시: " + "; ".join(why)
            self.say(f"[1회차] {task_id} t{n} {u['processed']:,} tok {r.get('wall_s')}s {tag}")
            if not why:
                sess = {k: rec[k] for k in ("session_id", "plan_hash", "tools_hash", "plan", "read_set", "run_dir",
                                            "steps_match_case1")}
                sess["try"] = n
                sess["time"] = rec["time"]
                self.save_session(task_id, sess)
                return sess
            if r.get("error", "") and r["error"].startswith("사용량 한도"):
                return None
        self.say(f"[1회차] {task_id}: {PLAN_TRIES}번 모두 실패, 2회차를 건너뜀")
        return None

    # 2회차 ------------------------------------------------------------------------------------
    def done_keys(self) -> dict:
        keys = {}
        for r in self.read_jsonl("runs.jsonl"):
            if r.get("status") == "ok":
                keys[(r["task"], r["case"], r["method"], r["rep"])] = r
        return keys

    def phase2(self, task_id: str, sess: dict, case: int, method: int, rep: int) -> Optional[dict]:
        if STOP.is_set():
            return None
        tpath = task_path(task_id)
        task = load_task(tpath)
        run_id = f"{task_id}-c{case}-m{method}-r{rep}"
        world = World.for_case(task, case)
        changed = world.changed_ids()
        changed_read = [i for i in sess.get("read_set") or [] if i in changed]
        prompt = method_message(task, method, changed_read)
        tools = BASE_TOOLS + (["peekit_check"] if method == 5 else [])
        cfg = {"task_path": tpath, "phase": 2, "case": case, "method": method, "plan": sess["plan"]}
        r = self.claude(run_id, prompt, cfg, tools, self.o.timeout2, resume=sess["session_id"])
        if not r or r.get("error") in ("stopped", "dry-run"):
            return None
        calls = [c for c in grade.read_log(os.path.join(r["run_dir"], "tools.jsonl")) if c.get("event") == "call"]
        parsed = r["parsed"]
        res = parsed.get("result") or {}
        sid2 = res.get("session_id") or (parsed.get("init") or {}).get("session_id")
        iso = isolation_problems(parsed, find_transcript(sid2))
        g = grade.grade_run(task, case, calls, sess["plan"])
        u = usage_of(res)
        by_tool: dict[str, dict] = {}
        for c in calls:
            b = by_tool.setdefault(c.get("tool"), {"calls": 0, "tokens": 0, "chars": 0})
            b["calls"] += 1
            b["tokens"] += c.get("tokens", 0)
            b["chars"] += c.get("chars", 0)
        peek = [c for c in calls if c.get("tool") == "peekit_check" and c.get("ok")]
        rec = {"task": task_id, "domain": task.get("domain"), "case": case, "verdict": g["verdict"],
               "method": method, "method_name": METHODS[method][0], "rep": rep,
               "status": "ok" if not r.get("error") else "error", "error": r.get("error"),
               "session1": sess["session_id"], "session2": sid2, "world_hash": world_hash(task, case),
               "plan_hash": sess.get("plan_hash"), "tools_hash": sess.get("tools_hash"), "model": self.o.model,
               "prompt": prompt, "changed_read": changed_read,
               "usage": u, "processed_tokens": u["processed"], "cost_usd": res.get("total_cost_usd"),
               "duration_ms": res.get("duration_ms"), "duration_api_ms": res.get("duration_api_ms"),
               "wall_s": r.get("wall_s"), "result_s": r.get("result_s"), "lingered": r.get("lingered"),
               "num_turns": res.get("num_turns"), "api_calls": len(parsed["turn_usage"]),
               "reread_tokens": sum(c.get("tokens", 0) for c in calls if c.get("tool") in REREAD_TOOLS),
               "tool_result_tokens": sum(c.get("tokens", 0) for c in calls),
               "n_read": by_tool.get("read", {}).get("calls", 0), "n_search": by_tool.get("search", {}).get("calls", 0),
               "n_peekit": len(peek), "peekit_verdicts": [c.get("verdict") for c in peek],
               "n_save_plan": by_tool.get("save_plan", {}).get("calls", 0), "by_tool": by_tool,
               "acts": [{"action": c.get("action"), "args": c.get("act_args"), "ok": c.get("ok"),
                         "contract_violated": c.get("contract_violated")} for c in calls if c.get("tool") == "act"],
               "asks": [c.get("reason") for c in calls if c.get("tool") == "ask_user"],
               "grade": g, "outcome": g["outcome"], "correct": g["correct"],
               "final_text": str(res.get("result") or "")[:500],
               "isolation": iso, "models": sorted((res.get("modelUsage") or {}).keys()),
               "claude_version": (parsed.get("init") or {}).get("claude_code_version"),
               "rate_limit": parsed.get("rate_limit"), "attempt": r.get("attempt"),
               "run_dir": os.path.relpath(r["run_dir"], self.out), "time": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.append("runs.jsonl", rec)
        with LOCK:
            self.done += 1
            k = self.done
        flag = "" if not iso else "  [격리: " + "; ".join(iso) + "]"
        err = f"  [오류: {r.get('error')}]" if r.get("error") else ""
        self.say(f"[{k}/{self.total}] {task_id} c{case}({g['verdict']}) m{method} r{rep}: {g['outcome']}, "
                 f"{u['processed']:,} tok, 다시 읽은 {rec['reread_tokens']:,} tok, {r.get('wall_s')}s{flag}{err}")
        return rec

    # 일정 ------------------------------------------------------------------------------------
    def jobs2(self, task_id: str, sess: dict, cases: list[int], methods: list[int], reps: int) -> list[tuple]:
        done = {} if self.o.force else self.done_keys()
        task = load_task(task_path(task_id))
        out = []
        for case in cases:
            wh = world_hash(task, case)
            for method in methods:
                for rep in range(1, reps + 1):
                    prev = done.get((task_id, case, method, rep))
                    if prev and prev.get("session1") == sess["session_id"] and prev.get("world_hash") == wh:
                        continue
                    out.append((task_id, sess, case, method, rep))
        return out

    def run(self, tasks: list[str], do1: bool, do2: bool, cases: list[int], methods: list[int], reps: int) -> None:
        pool = ThreadPoolExecutor(max_workers=self.o.jobs)
        futures = []
        flock = threading.Lock()

        def submit(fn, *a):
            fut = pool.submit(fn, *a)
            with flock:
                futures.append(fut)

        def after_plan(task_id: str) -> None:
            sess = self.phase1(task_id)
            if sess and do2:
                js = self.jobs2(task_id, sess, cases, methods, reps)
                with LOCK:
                    self.total += len(js)
                for j in js:
                    submit(self.phase2, *j)

        if do1:
            for t in tasks:
                submit(after_plan, t)
        else:
            sessions = self.sessions()
            for t in tasks:
                sess = sessions.get(t)
                if not sess:
                    self.say(f"! {t}: 1회차 세션 없음 (먼저 plan)")
                    continue
                h = plan_hash(load_task(task_path(t)))
                if sess.get("plan_hash") != h:
                    self.say(f"! {t}: 1회차 부분(요청, 월요일 데이터, 슬롯, action)이 1회차 뒤에 바뀜 "
                             f"({sess.get('plan_hash')} -> {h}). plan --force로 다시")
                    continue
                th = tools_hash(task_path(t))
                if sess.get("tools_hash") != th:
                    self.say(f"! {t}: 1회차 뒤에 도구 설명이 바뀜 (도구 해시 {sess.get('tools_hash')} -> {th}). plan --force로 다시")
                    continue
                js = self.jobs2(t, sess, cases, methods, reps)
                self.total += len(js)
                for j in js:
                    submit(self.phase2, *j)
        t0 = time.time()
        while True:
            with flock:
                pending = [f for f in futures if not f.done()]
            if not pending:
                break
            time.sleep(0.5)
        for f in futures:
            if f.exception():
                self.say(f"! 작업 오류: {f.exception()!r}")
        pool.shutdown()
        self.say(f"끝: {time.time() - t0:.0f}s" + (" (사용량 한도로 멈춤, 다시 실행하면 이어서 함)" if STOP.is_set() else ""))


# ---------------------------------------------------------------------------------------------
def regrade(out_dir: str) -> None:
    """runs.jsonl의 실행을 지금 작업 파일의 answer로 다시 채점한다. 바뀐 실행만 새 줄로 덧붙인다(요약은 마지막 줄을 씀)."""
    import summarize
    out_dir = os.path.abspath(out_dir)
    plans = {r.get("session_id"): r.get("plan") for r in grade.read_log(os.path.join(out_dir, "phase1.jsonl"))}
    rows = [r for r in summarize.latest(grade.read_log(os.path.join(out_dir, "runs.jsonl"))) if r.get("status") == "ok"]
    changed = stale = 0
    with open(os.path.join(out_dir, "runs.jsonl"), "a", encoding="utf-8") as f:
        for r in rows:
            task = load_task(task_path(r["task"]))
            if r.get("world_hash") != world_hash(task, r["case"]):
                stale += 1
                print(f"  건너뜀(changes가 바뀌어 다시 돌려야 함): {r['task']} c{r['case']} m{r['method']} r{r['rep']}")
                continue
            calls = [c for c in grade.read_log(os.path.join(out_dir, r["run_dir"], "tools.jsonl"))
                     if c.get("event") == "call"]
            g = grade.grade_run(task, r["case"], calls, plans.get(r.get("session1")) or {})
            if g != r.get("grade"):
                new = dict(r, grade=g, outcome=g["outcome"], correct=g["correct"],
                           regraded=time.strftime("%Y-%m-%d %H:%M:%S"))
                f.write(json.dumps(new, ensure_ascii=False) + "\n")
                if g["outcome"] != r.get("outcome"):
                    changed += 1
                    print(f"  {r['task']} c{r['case']} m{r['method']} r{r['rep']}: {r.get('outcome')} -> {g['outcome']}")
    print(f"다시 채점: 실행 {len(rows)}개 중 결과가 바뀐 것 {changed}개, changes가 바뀌어 건너뛴 것 {stale}개")
    summarize.main(out_dir, quiet=True)


def parse_list(s: Optional[str], default: list) -> list:
    if not s:
        return default
    out = []
    for part in s.split(","):
        part = part.strip()
        if "-" in part and part.replace("-", "").isdigit():
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part) if part.isdigit() else part)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="일상 시나리오 토큰 실험 실행기")
    ap.add_argument("cmd", choices=["validate", "plan", "run", "all", "smoke", "summary", "regrade"])
    ap.add_argument("--tasks", help="쉼표로 구분한 작업 id (기본: tasks/의 _로 시작하지 않는 전부)")
    ap.add_argument("--cases", help="예: 1-6, 4,5")
    ap.add_argument("--methods", help="예: 1-5, 5")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout1", type=int, default=900, help="1회차 시간 제한(초)")
    ap.add_argument("--timeout2", type=int, default=600, help="2회차 시간 제한(초)")
    ap.add_argument("--retries", type=int, default=2, help="시간 초과, 연결 실패 같은 기반 문제를 다시 하는 횟수")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--max-budget-usd", type=float, default=1.0, help="실행 하나의 비용 상한(폭주 방지)")
    ap.add_argument("--max-utilization", type=float, default=0.9,
                    help="주간 사용량 표시(rate_limit_event, 0~1)가 이 값 이상이면 새 실행을 멈춤")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    o = ap.parse_args()

    if o.cmd == "validate":
        import validate
        sys.exit(validate.main(parse_list(o.tasks, []) or None))
    if o.cmd == "summary":
        import summarize
        summarize.main(o.out)
        return
    if o.cmd == "regrade":
        regrade(o.out)
        return
    if o.cmd == "smoke":
        o.tasks = o.tasks or "_smoke"
        if o.out == os.path.join(HERE, "results"):
            o.out = os.path.join(HERE, "results", "smoke")
        o.cmd = "all"
    tasks = parse_list(o.tasks, list_tasks())
    if not tasks:
        sys.exit("작업 파일이 없음 (tasks/*.json)")
    for t in tasks:
        if not os.path.exists(task_path(str(t))):
            sys.exit(f"작업 파일 없음: {task_path(str(t))}")
    MAX_UTIL[0] = o.max_utilization
    cases = parse_list(o.cases, [1, 2, 3, 4, 5, 6])
    methods = parse_list(o.methods, [1, 2, 3, 4, 5])
    r = Runner(o)
    print(f"출력: {r.out}  작업 {len(tasks)}개  경우 {cases}  방법 {methods}  반복 {o.reps}  병렬 {o.jobs}  "
          f"모델 {o.model}  작업 폴더 {os.path.join(WORK_ROOT, r.label)}", flush=True)
    r.run([str(t) for t in tasks], do1=o.cmd in ("plan", "all"), do2=o.cmd in ("run", "all"),
          cases=cases, methods=methods, reps=o.reps)
    if o.cmd in ("run", "all") and not o.dry_run:
        import summarize
        summarize.main(o.out, quiet=True)


if __name__ == "__main__":
    main()
