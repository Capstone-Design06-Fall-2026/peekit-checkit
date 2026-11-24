"""Everyday benchmark fixtures and the public world model."""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any

# Installation exposes ui/ as peekit. The benchmark also runs from a bare checkout.
try:
    from peekit.core.world import *  # noqa: F403 (legacy public API)
except ModuleNotFoundError as exc:
    if exc.name != "peekit":
        raise
    from ui.core.world import *  # noqa: F403

HERE = os.path.dirname(os.path.abspath(__file__))
TASKS_DIR = os.environ.get("CHECKIT_TASKS_DIR") or os.path.join(os.path.dirname(HERE), "bench", "everyday", "tasks")


def task_path(task_id: str) -> str:
    return os.path.join(TASKS_DIR, f"{task_id}.json")


def load_task(path_or_id: str) -> dict:
    path = path_or_id if path_or_id.endswith(".json") else task_path(path_or_id)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def file_hash(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


PLAN_KEYS = ("task_id", "plan_day", "run_day", "request", "collections", "slots", "actions", "expected_plan")


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def plan_hash(task: dict) -> str:
    """1회차 상태를 정하는 부분(요청, 월요일 데이터, 슬롯, action, expected_plan)의 해시.
    경우의 changes나 answer만 고치면 바뀌지 않으므로 1회차를 다시 돌리지 않아도 된다."""
    return _sha({k: task.get(k) for k in PLAN_KEYS})


def world_hash(task: dict, case: int) -> str:
    """2회차 실행 하나를 정하는 부분(1회차 부분, budget, contracts, 그 경우의 changes)의 해시. answer는 빠진다
    (answer만 고쳤으면 run.py regrade로 다시 채점한다)."""
    return _sha({"plan": plan_hash(task), "budget": task.get("budget"), "contracts": task.get("contracts"),
                 "changes": get_case(task, case).get("changes")})


def list_tasks(include_hidden: bool = False) -> list[str]:
    """tasks/*.json의 작업 id. 이름이 _로 시작하는 것(_smoke 등)은 include_hidden일 때만."""
    if not os.path.isdir(TASKS_DIR):
        return []
    out = []
    for name in sorted(os.listdir(TASKS_DIR)):
        if name.endswith(".json") and (include_hidden or not name.startswith("_")):
            out.append(name[:-5])
    return out
