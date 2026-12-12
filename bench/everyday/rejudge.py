"""F6: 에이전트 없이 검증 서버만의 판정을 잰다 (prereg/2026-12-12.md의 F6).

    python rejudge.py --out results/f2-claude-opus-5-5-s1 [--repeat 5] [--jobs 4] [--tasks a,b]

받아들인 1회차 계획(sessions.json)마다, 원래 등록과 같은 입력(요청, 계획, 본 소스)으로 전처리를 --repeat번 다시 한 등록으로
경우 1~6의 세계에서 check()를 돌려 판정을 정답 판정과 비교한다. 결과는 그 폴더의 rejudge.jsonl에 덧붙이고, 이미 있는
(과제, 등록)은 건너뛴다. --repeat 0이면 원래 등록만 보므로 API를 부르지 않는다.
판정은 방법 5의 peekit_check와 같다(같은 세계, 같은 오늘 날짜). 다시 한 전처리가 내부 LLM의 API 오류로 끝나면 run.py처럼
전처리만 다시 하고, 잔액 부족이면 멈춘다.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import agent
from env import get_case, load_task, task_path
from peekit_checkit.core import engine
from peekit_checkit.providers import AnthropicLLM
from run import INTERNAL_MODEL, PRE_TRIES, PRE_WAIT, llm_fatal
from server import Everyday, llm_api_error

LOCK = threading.Lock()
STOP = threading.Event()


def verdicts(task_id: str, sess: dict, registration: dict) -> list[tuple[int, str]]:
    """등록 하나로 경우 1~6의 첫 판정."""
    out = []
    for case in range(1, 7):
        env = Everyday(task_path(task_id), 2, case=case, method=5, plan=json.loads(json.dumps(sess["plan"])),
                       registration=copy.deepcopy(registration), observed=sess.get("observed") or [])
        try:
            v = engine.check(env.registration, env.registry, today=env.today)["verdict"]
        except Exception as ex:  # noqa: BLE001 - 판정 오류도 한 결과로 남긴다
            v = f"ERROR {type(ex).__name__}"
        out.append((case, v))
    return out


def read(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="결과 폴더 (sessions.json이 있는 곳)")
    ap.add_argument("--repeat", type=int, default=0, help="계획마다 전처리를 다시 하는 횟수 (0이면 원래 등록만)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--tasks", default=None)
    o = ap.parse_args()
    out = os.path.abspath(o.out)
    with open(os.path.join(out, "sessions.json"), encoding="utf-8") as f:
        sessions = json.load(f)
    path = os.path.join(out, "rejudge.jsonl")
    done = {(j["task"], j["registration"]) for j in read(path)}
    tasks = [t for t in sessions if not o.tasks or t in o.tasks.split(",")]
    llm = AnthropicLLM(INTERNAL_MODEL)

    def write(task_id: str, which: str, registration: dict, extra: dict) -> None:
        task = load_task(task_path(task_id))
        rows = []
        for case, v in verdicts(task_id, sessions[task_id], registration):
            want = get_case(task, case)["answer"]["verdict"]
            rows.append({"task": task_id, "registration": which, "reg_ok": not registration.get("invalid"), "case": case,
                         "verdict": v, "expected": want, "match": v == want, **extra,
                         "time": time.strftime("%Y-%m-%d %H:%M:%S")})
        with LOCK:
            with open(path, "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            got = " ".join(r["verdict"] for r in rows)
            print(f"[{os.path.basename(out)}] {task_id} {which}: {got} / 정답 {' '.join(r['expected'] for r in rows)}", flush=True)

    def again(task_id: str, k: int) -> None:
        if STOP.is_set():
            return
        sess = sessions[task_id]
        env = Everyday(task_path(task_id), 1, plan=sess["plan"], observed=sess.get("observed") or [], llm=llm)
        api = None
        for n in range(1, PRE_TRIES + 1):
            pre = env.preprocess()
            api = llm_api_error(pre)
            if not api:
                break
            if llm_fatal(api):
                STOP.set()
                print(f"! 잔액, 키, 권한 문제로 멈춤: {api[:200]}", flush=True)
                return
            time.sleep(PRE_WAIT * n)
        if api:
            print(f"! {task_id} re{k}: 내부 LLM 오류로 건너뜀: {api[:200]}", flush=True)
            return
        write(task_id, f"re{k}", pre.registration, {"attempts": pre.attempts, "errors": pre.errors[:3],
                                                    "pre_cost_usd": agent.cost(pre.usage)})

    for t in tasks:
        if (t, "orig") not in done:
            write(t, "orig", sessions[t]["registration"], {})
    jobs = [(t, k) for t in tasks for k in range(1, o.repeat + 1) if (t, f"re{k}") not in done]
    with ThreadPoolExecutor(max_workers=o.jobs) as pool:
        for f in [pool.submit(again, t, k) for t, k in jobs]:
            if f.exception():
                print(f"! 작업 오류: {f.exception()!r}", flush=True)
    return 2 if STOP.is_set() else 0


if __name__ == "__main__":
    sys.exit(main())
