"""일상 시나리오 토큰 실험 실행기. bench/everyday에서 uv run --group bench로 돌린다(openai는 그룹 bench에만 있음).

    python run.py validate                     작업 파일 검사 (validate.py와 같음)
    python run.py plan  [--tasks a,b]          1회차: 작업마다 한 번. save_plan의 choices가 expected_plan과 다르면 다시(최대 3번).
                                               받아들인 계획은 PeekIt이 전처리해 등록한다(내부 LLM).
    python run.py run   [--tasks] [--cases 1-6] [--methods 1-5,7] [--reps 1]
                                               2회차: 1회차가 끝난 대화를 복사해 이어서
    python run.py all   [같은 옵션]            1회차 + 2회차 (1회차가 끝난 작업부터 2회차를 시작)
    python run.py preprocess [--tasks]         저장된 1회차 계획을 지금 코드로 다시 전처리해 등록만 바꾼다(에이전트는 다시 돌리지
                                               않음). 그 뒤 run을 하면 등록이 바뀐 방법 5 실행만 다시 한다.
    python run.py smoke                        tasks/_smoke.json으로 끝까지 (결과는 results/smoke/)
    python run.py summary [--out DIR]          요약 표 (summarize.py)
    python run.py regrade [--out DIR]          answer만 고친 뒤 기록으로 다시 채점 (changes가 바뀐 실행은 건너뜀)

공통 옵션: --provider anthropic|openai, --model(기본 claude-haiku-5-5 / gpt-5.4-mini),
          --effort(주 에이전트 추론 강도),
          --out DIR(기본 results),
          --jobs 4, --max-turns 40, --retries 2, --force(이미 끝난 실행도 다시), --dry-run(할 일만 보여 줌).
          PeekIt 전처리는 실제 사용과 같은 코어 모델(claude-haiku-5-5)로만 돈다.
키: ANTHROPIC_API_KEY(Anthropic 주 에이전트와 PeekIt 내부 LLM), OPENAI_API_KEY(OpenAI 주 에이전트)

주 에이전트는 이 프로세스가 API로 직접 돌리는 도구 호출 반복이다(agent.py). 도구 환경(server.py)도 같은 프로세스 안에 있다.

결과(--out 아래)
    meta.jsonl      실행기를 돌릴 때마다 한 줄 (명령, 커밋, 작업 트리에 커밋 안 한 변경이 있는지, 패키지 버전)
    sessions.json   작업마다 받아들인 1회차(대화 파일, 계획, 본 소스, PeekIt 등록, 작업 파일 해시)
    phase1.jsonl    1회차 시도마다 한 줄
    runs.jsonl      2회차 실행마다 한 줄 (사용량, 도구 결과 토큰, 실행 호출, 채점)
    logs/<run_id>/  prompt.txt, transcript.json(대화), tools.jsonl(도구 호출과 전처리 기록)

사용량: usage는 주 에이전트, internal_usage는 2회차에 PeekIt 내부 LLM이 쓴 것(계획을 다시 저장할 때),
preprocess_usage는 방법 5 실행이 쓰는 1회차 등록의 전처리 비용이다. processed_tokens는 셋의 합(주 지표).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import agent
import grade
from env import World, list_tasks, load_task, plan_hash, task_path, world_hash
from peekit_checkit.providers import AnthropicLLM
from peekit_checkit.providers.config import DEFAULT_MODELS
from server import LATE_TOOLS, Everyday, llm_api_error

INTERNAL_MODEL = DEFAULT_MODELS["anthropic"]

HERE = os.path.dirname(os.path.abspath(__file__))
REREAD_TOOLS = ("search", "read", "peekit_check")
METHODS = {1: ("continue", "그대로 이어 하기"), 2: ("reread_all", "전부 다시 읽기"), 3: ("self_check", "확인 지시"),
           4: ("changed_list", "바뀐 것 목록 주기"), 5: ("peekit", "PeekIt CheckIt"),
           7: ("peekit_plain", "PeekIt CheckIt (제품 안내만)")}
# 6은 0.7.0에서 없앤 BAZE 검토의 번호라 다시 쓰지 않는다. 7은 판정과 등록은 5와 같고, peekit_check가 제품(0.8.2)의 훅 거부
# 문구와 peekit_status만큼만 알려 준다(바뀐 위치만, 이유, 새 값, 할 일은 없음).
PEEKIT_METHODS = (5, 7)
ASK = "실행할 수 없거나 사용자에게 물어야 하면 ask_user를 호출해 주세요."
PLAN_TRIES = 3
PRE_TRIES = 3                     # 1회차 전처리가 내부 LLM API 오류로 끝나면 전처리만 다시 하는 횟수
PRE_WAIT = 30                     # 그 사이에 기다리는 초 (속도 제한, 과부하가 풀리게)

LOCK = threading.Lock()
STOP = threading.Event()          # 키나 결제 문제처럼 다시 해도 안 되는 오류가 나면 새 실행을 멈춘다


# ---------------------------------------------------------------------------------------------
# 첫 메시지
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
    elif method in PEEKIT_METHODS:
        body = "실행하기 전에 peekit_check로 계획을 확인하고 그 판정에 따라 실행해 주세요."
    else:
        raise ValueError(method)
    return f"{head} {body} {ASK}"


def tools_hash(tpath: str) -> str:
    """도구 정의(이름, 설명, 인자, 2회차에만 보이는 도구 포함)의 해시. 1회차 뒤에 도구 설명이 바뀌면 2회차가 같은 상태에서
    시작하지 않는다."""
    defs = Everyday(tpath, 1).tool_defs()
    return hashlib.sha256(json.dumps(defs, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def registration_id(registration: dict) -> str:
    return hashlib.sha256(json.dumps(registration, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]


def llm_fatal(error: str) -> bool:
    """내부 LLM의 API 오류 가운데 다시 해도 안 되는 것 (잔액 부족, 키, 권한, 잘못된 요청). 이러면 모든 실행을 멈춘다."""
    return bool(re.search(r"\b(BadRequestError|AuthenticationError|PermissionDeniedError|NotFoundError)\b", error)) \
        or "credit balance" in error


def unfinished(res) -> Optional[str]:
    """주 에이전트가 답을 끝내지 못하고 멈춘 까닭 (API 호출 상한, 잘림, 거절). API 오류와 달리 에이전트가 한 일이라
    그대로 채점한다."""
    if res is None:
        return None
    if res.stop == "max_turns":
        return "max_turns"
    return res.stop if res.stop in agent.UNFINISHED else None


def fatal(ex: Exception) -> bool:
    """다시 해도 안 되는 API 오류 (키, 권한, 잘못된 요청, 잔액 부족). Anthropic의 잔액 부족은 400이고, OpenAI의 잔액 부족은
    429(insufficient_quota)라 속도 제한과 코드로 가른다."""
    if getattr(ex, "status_code", None) in (400, 401, 403, 404):
        return True
    return getattr(ex, "code", None) == "insufficient_quota" or "insufficient_quota" in str(ex)


class Runner:
    def __init__(self, opts):
        self.o = opts
        self.out = os.path.abspath(opts.out)
        self.logs = os.path.join(self.out, "logs")
        os.makedirs(self.logs, exist_ok=True)
        self.model = opts.model or agent.PROVIDERS[opts.provider]
        self.agent = None if opts.dry_run else agent.make_agent(opts.provider, self.model, opts.effort)
        self.llm = AnthropicLLM(INTERNAL_MODEL)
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

    def same_agent(self, sess: dict) -> bool:
        return (sess.get("provider") == self.o.provider and sess.get("model") == self.model
                and sess.get("effort") == self.o.effort)

    def converse(self, run_id: str, make_env, transcript: list, prompt: str) -> Optional[dict]:
        """주 에이전트를 한 번 돌린다. API 오류(SDK가 다시 해도 실패한 것)는 --retries만큼 새 기록으로 다시."""
        last = None
        for attempt in range(1, self.o.retries + 2):
            if STOP.is_set():
                return None
            rid = f"{run_id}-a{attempt}"
            run_dir = os.path.join(self.logs, rid)
            if self.o.dry_run:
                self.say(f"[dry-run] {rid} ({self.o.provider} {self.model}, 대화 {len(transcript)}개 이어서)\n  prompt: {prompt}")
                return None
            if os.path.exists(run_dir):           # 다시 돌리는 실행이면 옛 기록을 지우지 않고 옆으로 옮긴다
                k = 1
                while os.path.exists(f"{run_dir}.old{k}"):
                    k += 1
                os.rename(run_dir, f"{run_dir}.old{k}")
            os.makedirs(run_dir)
            with open(os.path.join(run_dir, "prompt.txt"), "w", encoding="utf-8") as f:
                f.write(prompt)
            env = make_env(os.path.join(run_dir, "tools.jsonl"))
            t0 = time.time()
            res, err = None, None
            try:
                res = self.agent.run(transcript, prompt, env.tool_defs(), env.call, self.o.max_turns, late=LATE_TOOLS,
                                     show=[n for n in LATE_TOOLS if n in env.tool_names])
            except Exception as ex:  # noqa: BLE001 - API 오류는 기록하고 다시 한다
                err = f"{type(ex).__name__}: {str(ex)[:300]}"
                if fatal(ex):
                    STOP.set()
            if res is not None:
                with open(os.path.join(run_dir, "transcript.json"), "w", encoding="utf-8") as f:
                    json.dump(res.transcript, f, ensure_ascii=False)
            last = {"run_dir": run_dir, "env": env, "result": res, "error": err, "unfinished": unfinished(res),
                    "attempt": attempt, "wall_s": round(time.time() - t0, 1)}
            if err is None or res is not None:
                return last
            env.close()
            self.say(f"  ! {rid}: {err}" + ("" if STOP.is_set() else " -> 다시"))
            if STOP.is_set():
                return last
        return last

    # 1회차 ------------------------------------------------------------------------------------
    def phase1(self, task_id: str) -> Optional[dict]:
        tpath = task_path(task_id)
        task = load_task(tpath)
        h = plan_hash(task)
        th = tools_hash(tpath)
        old = self.sessions().get(task_id)
        if old and old.get("plan_hash") == h and old.get("tools_hash") == th and self.same_agent(old) and not self.o.force:
            self.say(f"= {task_id} 1회차: 저장된 1회차 {old['session_id']} 사용")
            return old
        expected = {k: str(v) for k, v in (task.get("expected_plan") or {}).items()}
        for n in range(1, PLAN_TRIES + 1):
            if STOP.is_set():
                return None
            r = self.converse(f"{task_id}-plan-t{n}", lambda log: Everyday(tpath, 1, llm=self.llm, log=log),
                              [], task["request"])
            if not r:
                return None
            env, res = r["env"], r["result"]
            calls = [c for c in grade.read_log(os.path.join(r["run_dir"], "tools.jsonl")) if c.get("event") == "call"]
            plan = env.plan
            acts = [c for c in calls if c.get("tool") == "act"]
            asks = [c for c in calls if c.get("tool") == "ask_user"]
            choices = {k: str(v) for k, v in ((plan or {}).get("choices") or {}).items() if v is not None}
            why = []
            if r.get("error"):
                why.append(r["error"])
            if r.get("unfinished"):
                why.append(f"응답이 끝나지 않음 ({r['unfinished']})")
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
            pre, api = None, None
            if not why:
                pre = env.preprocess()      # PeekIt 등록: 실제 사용에서 계획을 저장할 때 하는 일
                for k in range(1, PRE_TRIES + 1):
                    api = llm_api_error(pre)
                    if not api or k == PRE_TRIES or STOP.is_set():
                        break
                    if llm_fatal(api):
                        STOP.set()
                        break
                    self.say(f"  ! {task_id} t{n} 전처리 내부 LLM 오류, {PRE_WAIT * k}초 뒤 전처리만 다시: {api[:160]}")
                    time.sleep(PRE_WAIT * k)
                    pre = env.preprocess()
                if api:
                    if llm_fatal(api):
                        STOP.set()
                    why.append(f"내부 LLM 오류: {api}")
            env.close()
            read_set = []
            for c in calls:
                if c.get("tool") == "read" and c.get("ok") and c.get("item_id") not in read_set:
                    read_set.append(c.get("item_id"))
            usages = res.usages if res else []
            u = agent.total(usages)
            sid = os.path.relpath(r["run_dir"], self.out)
            rec = {"task": task_id, "try": n, "run_dir": sid, "session_id": sid, "accepted": not why, "why": why,
                   "infra_error": bool(api) or bool(r.get("error")),
                   "plan_hash": h, "tools_hash": th, "provider": self.o.provider, "model": self.model, "effort": self.o.effort, "plan": plan,
                   "steps_match_case1": grade.steps_match(task, plan) if plan else False,
                   "read_set": read_set, "n_search": sum(1 for c in calls if c.get("tool") == "search"),
                   "n_read": sum(1 for c in calls if c.get("tool") == "read"),
                   "tool_result_tokens": sum(c.get("tokens", 0) for c in calls),
                   "usage": u, "cost_usd": agent.cost(usages), "num_turns": res.turns if res else None,
                   "wall_s": r.get("wall_s"), "time": time.strftime("%Y-%m-%d %H:%M:%S")}
            if pre is not None:
                rec["preprocess"] = {"ok": pre.ok, "attempts": pre.attempts, "errors": pre.errors,
                                     "warnings": pre.warnings, "usage": agent.total(pre.usage),
                                     "cost_usd": agent.cost(pre.usage)}
            self.append("phase1.jsonl", rec)
            tag = "OK" if not why else "다시: " + "; ".join(why)
            if pre is not None:
                tag += f", PeekIt 등록 {'성공' if pre.ok else '실패: ' + '; '.join(pre.errors)[:200]}" \
                       f" (내부 {agent.total(pre.usage)['processed']:,} tok)"
            self.say(f"[1회차] {task_id} t{n} {u['processed']:,} tok {r.get('wall_s')}s {tag}")
            if not why:
                sess = {k: rec[k] for k in ("session_id", "plan_hash", "tools_hash", "provider", "model", "effort", "plan",
                                            "read_set", "run_dir", "steps_match_case1", "try", "time")}
                sess["transcript"] = os.path.join(sid, "transcript.json")
                sess["observed"] = list(env.observed)
                sess["registration"] = pre.registration
                sess["registration_id"] = registration_id(pre.registration)
                sess["preprocess_usages"] = pre.usage
                self.save_session(task_id, sess)
                return sess
            if STOP.is_set() or api:      # 내부 LLM 오류면 계획을 새로 세우지 않고 이 작업을 건너뛴다(다음 실행에서 다시)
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
        with open(os.path.join(self.out, sess["transcript"]), encoding="utf-8") as f:
            transcript = json.load(f)

        def make_env(log):
            return Everyday(tpath, 2, case=case, method=method, plan=json.loads(json.dumps(sess["plan"])),
                            registration=sess["registration"] if method in PEEKIT_METHODS else None,
                            observed=sess.get("observed") or [], llm=self.llm, log=log)

        r = self.converse(run_id, make_env, transcript, prompt)
        if not r:
            return None
        env, res = r["env"], r["result"]
        env.close()
        calls = [c for c in grade.read_log(os.path.join(r["run_dir"], "tools.jsonl")) if c.get("event") == "call"]
        g = grade.grade_run(task, case, calls, sess["plan"])
        usages = res.usages if res else []
        pre = sess.get("preprocess_usages") or [] if method in PEEKIT_METHODS else []
        u, iu, pu = agent.total(usages), agent.total(env.internal_usage), agent.total(pre)
        by_tool: dict[str, dict] = {}
        for c in calls:
            b = by_tool.setdefault(c.get("tool"), {"calls": 0, "tokens": 0, "chars": 0})
            b["calls"] += 1
            b["tokens"] += c.get("tokens", 0)
            b["chars"] += c.get("chars", 0)
        peek = [c for c in calls if c.get("tool") == "peekit_check" and c.get("ok")]
        # API 오류(주 에이전트, 또는 다시 저장할 때의 내부 LLM)로 끝난 실행은 실험 장치의 실패라 빼고 다음에 다시 돌린다.
        # 주 에이전트가 끝내지 못한 것(API 호출 상한, 잘림, 거절)은 그 방법의 결과라 status ok로 두고 그대로 채점한다.
        error = r.get("error") or (f"내부 LLM 오류: {env.api_errors[0]}" if env.api_errors else None)
        if env.api_errors and llm_fatal(env.api_errors[0]):
            STOP.set()
        rec = {"task": task_id, "domain": task.get("domain"), "case": case, "verdict": g["verdict"],
               "method": method, "method_name": METHODS[method][0], "rep": rep,
               "status": "ok" if not error else "error", "error": error, "unfinished": r.get("unfinished"),
               "session1": sess["session_id"], "world_hash": world_hash(task, case),
               "plan_hash": sess.get("plan_hash"), "tools_hash": sess.get("tools_hash"),
               "registration_id": sess.get("registration_id") if method in PEEKIT_METHODS else None,
               "provider": self.o.provider, "model": self.model, "effort": self.o.effort, "internal_model": INTERNAL_MODEL,
               "prompt": prompt, "changed_read": changed_read,
               "usage": u, "internal_usage": iu, "preprocess_usage": pu,
               "main_processed_tokens": u["processed"],
               "processed_tokens": u["processed"] + iu["processed"] + pu["processed"],
               "cost_usd": agent.cost(usages + env.internal_usage + pre),
               "wall_s": r.get("wall_s"), "num_turns": res.turns if res else None, "api_calls": u["calls"],
               "reread_tokens": sum(c.get("tokens", 0) for c in calls if c.get("tool") in REREAD_TOOLS),
               "tool_result_tokens": sum(c.get("tokens", 0) for c in calls),
               "n_read": by_tool.get("read", {}).get("calls", 0), "n_search": by_tool.get("search", {}).get("calls", 0),
               "n_peekit": len(peek), "peekit_verdicts": [c.get("verdict") for c in peek],
               "n_save_plan": by_tool.get("save_plan", {}).get("calls", 0), "by_tool": by_tool,
               "acts": [{"action": c.get("action"), "args": c.get("act_args"), "ok": c.get("ok")}
                        for c in calls if c.get("tool") == "act"],
               "asks": [c.get("reason") for c in calls if c.get("tool") == "ask_user"],
               "grade": g, "outcome": g["outcome"], "correct": g["correct"],
               "final_text": (res.final_text if res else "")[:500], "stop": res.stop if res else None,
               "attempt": r.get("attempt"), "run_dir": os.path.relpath(r["run_dir"], self.out),
               "time": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.append("runs.jsonl", rec)
        with LOCK:
            self.done += 1
            k = self.done
        err = f"  [오류: {error}]" if error else (f"  [끝내지 못함: {r['unfinished']}]" if r.get("unfinished") else "")
        inner = f" (PeekIt 내부 {iu['processed'] + pu['processed']:,})" if method in PEEKIT_METHODS else ""
        self.say(f"[{k}/{self.total}] {task_id} c{case}({g['verdict']}) m{method} r{rep}: {g['outcome']}, "
                 f"{rec['processed_tokens']:,} tok{inner}, 다시 읽은 {rec['reread_tokens']:,} tok, {r.get('wall_s')}s{err}")
        return rec

    def repreprocess(self, task_id: str) -> None:
        """저장된 1회차 계획과 본 소스로 전처리만 다시 한다."""
        sess = self.sessions().get(task_id)
        if not sess or not self.same_agent(sess):
            self.say(f"! {task_id}: 이 에이전트의 1회차가 없음 (먼저 plan)")
            return
        log = os.path.join(self.logs, f"{task_id}-preprocess-{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
        env = Everyday(task_path(task_id), 1, plan=sess["plan"], observed=sess.get("observed") or [], llm=self.llm,
                       log=log)
        pre = env.preprocess()
        env.close()
        sess = dict(sess, registration=pre.registration, registration_id=registration_id(pre.registration),
                    preprocess_usages=pre.usage)
        self.save_session(task_id, sess)
        self.append("preprocess.jsonl", {"task": task_id, "session_id": sess["session_id"], "ok": pre.ok,
                                         "attempts": pre.attempts, "errors": pre.errors, "warnings": pre.warnings,
                                         "usage": agent.total(pre.usage), "cost_usd": agent.cost(pre.usage),
                                         "registration_id": sess["registration_id"], "log": os.path.relpath(log, self.out),
                                         "time": time.strftime("%Y-%m-%d %H:%M:%S")})
        self.say(f"[전처리] {task_id}: {'성공' if pre.ok else '실패: ' + '; '.join(pre.errors)[:200]} "
                 f"(시도 {pre.attempts}, 내부 {agent.total(pre.usage)['processed']:,} tok)"
                 + (f" 경고: {'; '.join(pre.warnings)[:200]}" if pre.warnings else ""))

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
                    if prev and prev.get("session1") == sess["session_id"] and prev.get("world_hash") == wh                             and (method not in PEEKIT_METHODS or prev.get("registration_id") == sess.get("registration_id")):
                        continue
                    out.append((task_id, sess, case, method, rep))
        return out

    def write_meta(self) -> None:
        """이 실행기를 돌린 코드와 인자를 meta.jsonl에 한 줄로 남긴다. 결과마다 어느 커밋으로 돌았는지 거꾸로 찾을 수 있게."""
        import platform
        import subprocess
        from importlib import metadata

        def git(*a):
            try:
                return subprocess.run(["git", *a], cwd=HERE, capture_output=True, text=True, timeout=20).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                return None

        def ver(pkg):
            try:
                return metadata.version(pkg)
            except metadata.PackageNotFoundError:
                return None

        import peekit_checkit
        dirty = git("status", "--porcelain", "--", ".", "../../peekit_checkit")
        self.append("meta.jsonl", {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "argv": sys.argv[1:],
                                   "commit": git("rev-parse", "HEAD"), "dirty": bool(dirty), "dirty_files": (dirty or "").splitlines()[:20],
                                   "peekit_checkit": os.path.dirname(os.path.abspath(peekit_checkit.__file__)),
                                   "python": platform.python_version(), "anthropic": ver("anthropic"), "openai": ver("openai"),
                                   "provider": self.o.provider, "model": self.model, "effort": self.o.effort,
                                   "internal_model": INTERNAL_MODEL})

    def run(self, tasks: list[str], do1: bool, do2: bool, cases: list[int], methods: list[int], reps: int) -> None:
        if not self.o.dry_run:
            self.write_meta()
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
                    self.say(f"! {t}: 1회차 없음 (먼저 plan)")
                    continue
                if not self.same_agent(sess):
                    self.say(f"! {t}: 1회차 에이전트({sess.get('provider')} {sess.get('model')} effort {sess.get('effort')})가 지금과 다름. plan으로 다시")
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
        self.say(f"끝: {time.time() - t0:.0f}s" + (" (다시 해도 안 되는 API 오류로 멈춤)" if STOP.is_set() else ""))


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
    ap.add_argument("cmd", choices=["validate", "plan", "run", "all", "smoke", "summary", "regrade", "preprocess"])
    ap.add_argument("--tasks", help="쉼표로 구분한 작업 id (기본: tasks/의 _로 시작하지 않는 전부)")
    ap.add_argument("--cases", help="예: 1-6, 4,5")
    ap.add_argument("--methods", help="예: 1-5, 5, 2,3,5,7")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    ap.add_argument("--provider", choices=sorted(agent.PROVIDERS), default="anthropic")
    ap.add_argument("--model", help="주 에이전트 모델 (기본: anthropic claude-haiku-5-5, openai gpt-5.4-mini)")
    ap.add_argument("--effort", choices=["minimal", "low", "medium", "high", "xhigh", "max"],
                    help="주 에이전트 추론 강도 (기본: anthropic 모델 기본값, openai medium)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--max-turns", type=int, default=40, help="실행 하나에서 주 에이전트 API 호출 상한(폭주 방지)")
    ap.add_argument("--retries", type=int, default=2, help="API 오류를 새 기록으로 다시 하는 횟수")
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
    cases = parse_list(o.cases, [1, 2, 3, 4, 5, 6])
    methods = parse_list(o.methods, [1, 2, 3, 4, 5])      # 7은 고를 때만 돈다
    if any(m not in METHODS for m in methods):
        sys.exit(f"방법은 {', '.join(map(str, METHODS))}만 있음 (받은 값: {methods})")
    r = Runner(o)
    if o.cmd == "preprocess":
        with ThreadPoolExecutor(max_workers=o.jobs) as pool:
            list(pool.map(r.repreprocess, [str(t) for t in tasks]))
        return
    print(f"출력: {r.out}  작업 {len(tasks)}개  경우 {cases}  방법 {methods}  반복 {o.reps}  병렬 {o.jobs}  "
          f"주 에이전트 {o.provider} {r.model} effort {o.effort or '기본'}  PeekIt 내부 {INTERNAL_MODEL}", flush=True)
    r.run([str(t) for t in tasks], do1=o.cmd in ("plan", "all"), do2=o.cmd in ("run", "all"),
          cases=cases, methods=methods, reps=o.reps)
    if o.cmd in ("run", "all") and not o.dry_run:
        import summarize
        summarize.main(o.out, quiet=True)


if __name__ == "__main__":
    main()
