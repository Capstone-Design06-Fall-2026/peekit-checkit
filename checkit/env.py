"""일상 시나리오 실험의 데이터 모델 (SPEC.md 2, 3절).

작업 파일을 읽어 월요일 데이터(World)를 만들고, 경우의 changes를 적용해 금요일 데이터를 만든다.
require, choose, budget, 실행 인자, contracts 계산도 여기에 둔다.

server.py, peekit.py, validate.py, run.py가 쓴다. 채점기(grade.py)는 쓰지 않는다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from typing import Any, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
TASKS_DIR = os.environ.get("CHECKIT_TASKS_DIR") or os.path.join(os.path.dirname(HERE), "bench", "everyday", "tasks")

VERDICTS = ("KEEP", "REFRESH", "REPLAN", "BLOCK")
STRENGTH = {v: i for i, v in enumerate(VERDICTS)}
CASE_VERDICT = {1: "KEEP", 2: "KEEP", 3: "KEEP", 4: "REFRESH", 5: "REPLAN", 6: "BLOCK"}
OPS = ("==", "!=", ">=", "<=", ">", "<", "in", "contains", "len<=")
PSEUDO = ("id", "version")          # 항목 fields에 없으면 ref가 항목 id와 장치가 붙인 버전을 가리킨다


class Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = Missing()


# ---------------------------------------------------------------------------------------------
# 작업 파일
# ---------------------------------------------------------------------------------------------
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


def get_case(task: dict, case: int) -> dict:
    for c in task.get("cases", []):
        if c.get("case") == case:
            return c
    raise KeyError(f"{task.get('task_id')}: case {case} 없음")


def slot_def(task: dict, slot: str) -> Optional[dict]:
    for s in task.get("slots", []):
        if s.get("slot") == slot:
            return s
    return None


# ---------------------------------------------------------------------------------------------
# 숫자
# ---------------------------------------------------------------------------------------------
def is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def num(x: Any) -> Any:
    """곱하거나 더한 값을 보기 좋게: 정수와 같은 실수는 정수로, 나머지는 소수 6자리."""
    if isinstance(x, float):
        if x.is_integer():
            return int(x)
        return round(x, 6)
    return x


def fmt(v: Any) -> str:
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is MISSING:
        return "(없음)"
    return str(v)


# ---------------------------------------------------------------------------------------------
# 월요일/금요일 데이터
# ---------------------------------------------------------------------------------------------
class World:
    """항목 = {"id", "collection", "fields", "detail", "version"}. 월요일 버전은 모두 1.

    changes를 적용하면 바뀐 항목(set, detail)은 버전이 1 오른다(연산이 여러 개여도 한 번).
    add로 새로 생긴 항목은 버전 1, remove된 항목은 사라진다. 컬렉션도 안에서 무엇이든 바뀌면 버전이 1 오른다.
    """

    def __init__(self, task: dict, changes: Optional[list] = None):
        self.task = task
        self.items: dict[str, dict] = {}
        self.colls: dict[str, list[str]] = {}
        self.coll_version: dict[str, int] = {}
        self.bumped: set[str] = set()
        self.added: set[str] = set()
        self.removed: set[str] = set()
        self.touched_colls: set[str] = set()
        for cname, c in (task.get("collections") or {}).items():
            self.colls[cname] = []
            self.coll_version[cname] = 1
            for it in c.get("items") or []:
                self._put(cname, it)
        for ch in changes or []:
            self._apply(ch)
        for iid in self.bumped:
            if iid in self.items and iid not in self.added:
                self.items[iid]["version"] += 1
        for cname in self.touched_colls:
            if cname in self.coll_version:
                self.coll_version[cname] += 1

    @classmethod
    def for_case(cls, task: dict, case: Optional[int]) -> "World":
        if case is None:
            return cls(task)
        return cls(task, get_case(task, case).get("changes") or [])

    def _put(self, cname: str, it: dict) -> None:
        iid = str(it["id"])
        self.items[iid] = {"id": iid, "collection": cname, "fields": copy.deepcopy(it.get("fields") or {}),
                           "detail": it.get("detail") or "", "version": 1}
        self.colls.setdefault(cname, []).append(iid)

    def _apply(self, ch: dict) -> None:
        op = ch.get("op")
        if op == "add":
            cname = ch["collection"]
            self.colls.setdefault(cname, [])
            self.coll_version.setdefault(cname, 1)
            self._put(cname, ch["item"])
            self.added.add(str(ch["item"]["id"]))
            self.touched_colls.add(cname)
            return
        iid = str(ch.get("id"))
        it = self.items.get(iid)
        if it is None:
            raise KeyError(f"changes의 {op}: 없는 항목 {iid}")
        if op == "set":
            it["fields"][ch["field"]] = copy.deepcopy(ch["value"])
            self.bumped.add(iid)
        elif op == "detail":
            it["detail"] = ch.get("text") or ""
            self.bumped.add(iid)
        elif op == "remove":
            del self.items[iid]
            self.colls[it["collection"]].remove(iid)
            self.removed.add(iid)
            self.bumped.discard(iid)
        else:
            raise ValueError(f"모르는 changes 연산: {op}")
        self.touched_colls.add(it["collection"])

    # 조회 ------------------------------------------------------------------------------------
    def get(self, iid: Any) -> Optional[dict]:
        if iid is None:
            return None
        return self.items.get(str(iid))

    def items_in(self, cname: str) -> list[dict]:
        return [self.items[i] for i in self.colls.get(cname, [])]

    def changed_ids(self) -> set[str]:
        """월요일에 있던 항목 가운데 버전이 오르거나 사라진 것 (방법 4의 바뀐 항목)."""
        return {i for i in self.bumped if i not in self.added} | set(self.removed)


def value(item: Optional[dict], field: str) -> Any:
    if item is None:
        return MISSING
    f = item["fields"]
    if field in f:
        return f[field]
    if field == "id":
        return item["id"]
    if field == "version":
        return item["version"]
    return MISSING


# ---------------------------------------------------------------------------------------------
# require, choose
# ---------------------------------------------------------------------------------------------
def check_req(item: dict, req: dict) -> tuple[bool, str]:
    field, op, target = req.get("field"), req.get("op"), req.get("value")
    v = value(item, field)
    if v is MISSING:
        return False, f"{field} 없음"
    try:
        if op == "==":
            ok = v == target
        elif op == "!=":
            ok = v != target
        elif op == ">=":
            ok = v >= target
        elif op == "<=":
            ok = v <= target
        elif op == ">":
            ok = v > target
        elif op == "<":
            ok = v < target
        elif op == "in":
            ok = isinstance(target, list) and v in target
        elif op == "contains":
            ok = isinstance(v, list) and target in v
        elif op == "len<=":
            ok = len(v) <= target
        else:
            return False, f"모르는 연산 {op}"
    except TypeError:
        ok = False
    return bool(ok), f"{field}={fmt(v)} (조건 {op} {fmt(target)})"


def satisfies(item: Optional[dict], slot: dict) -> tuple[bool, list[str]]:
    if item is None:
        return False, ["항목 없음"]
    fails = []
    for req in slot.get("require") or []:
        ok, why = check_req(item, req)
        if not ok:
            fails.append(why)
    return not fails, fails


def choose_rule(slot: dict) -> tuple[str, Optional[str]]:
    ch = slot.get("choose") or {}
    if "min" in ch:
        return "min", ch["min"]
    if "max" in ch:
        return "max", ch["max"]
    return "only", None


def candidates(world: World, slot: dict, exclude: tuple = ()) -> list[dict]:
    return [it for it in world.items_in(slot.get("collection")) if it["id"] not in exclude and satisfies(it, slot)[0]]


def rank(slot: dict, items: list[dict]) -> list[dict]:
    """choose 기준으로 좋은 것부터. 같은 값이면 컬렉션 순서."""
    kind, field = choose_rule(slot)
    if kind == "only" or not field:
        return list(items)

    def key(it):
        v = value(it, field)
        return v if is_num(v) else float("inf") if kind == "min" else float("-inf")

    return sorted(items, key=key, reverse=(kind == "max"))


def solve_slot(world: World, slot: dict) -> dict:
    """{"choice": id 또는 None, "tie": bool, "cands": [id...]}"""
    cands = rank(slot, candidates(world, slot))
    kind, field = choose_rule(slot)
    out = {"choice": None, "tie": False, "cands": [c["id"] for c in cands]}
    if not cands:
        return out
    if kind == "only":
        out["choice"] = cands[0]["id"] if len(cands) == 1 else None
        out["tie"] = len(cands) > 1
        return out
    out["choice"] = cands[0]["id"]
    if len(cands) > 1 and value(cands[0], field) == value(cands[1], field):
        out["tie"] = True
    return out


def solve(world: World, task: dict) -> tuple[dict, dict]:
    """슬롯마다 require와 choose로 고른 계획. (choices, 슬롯별 solve_slot 결과)"""
    choices, info = {}, {}
    for s in task.get("slots") or []:
        r = solve_slot(world, s)
        info[s["slot"]] = r
        choices[s["slot"]] = r["choice"]
    return choices, info


# ---------------------------------------------------------------------------------------------
# budget, 실행 인자, contracts
# ---------------------------------------------------------------------------------------------
def budget_total(task: dict, world: World, choices: dict) -> Any:
    b = task.get("budget")
    if not b:
        return None
    total = 0
    for t in b.get("terms") or []:
        v = value(world.get(choices.get(t.get("slot"))), t.get("field"))
        if not is_num(v):
            return MISSING
        total += v * t.get("times", 1) * t.get("rate", 1)
    return num(total)


def is_text_spec(spec: Any) -> bool:
    return isinstance(spec, dict) and "text" in spec


def arg_value(task: dict, world: World, spec: Any, item: Optional[dict], choices: dict) -> Any:
    """인자 하나의 값. text 인자는 {"text": 설명, "max_len": 제한 또는 None}."""
    if not isinstance(spec, dict):
        return spec
    if "ref" in spec:
        v = value(item, spec["ref"])
        if "times" in spec and is_num(v):
            v = num(v * spec["times"])
        return v
    if "const" in spec:
        return spec["const"]
    if spec.get("total"):
        return budget_total(task, world, choices)
    if "text" in spec:
        lim = value(item, spec["max_len_ref"]) if spec.get("max_len_ref") else None
        return {"text": spec["text"], "max_len": None if lim is MISSING else lim}
    return MISSING


def canonical_args(task: dict, world: World, adef: dict, choices: dict) -> dict:
    item = world.get(choices.get(adef.get("slot")))
    return {k: arg_value(task, world, spec, item, choices) for k, spec in (adef.get("args") or {}).items()}


def plan_acts(task: dict, world: World, choices: dict) -> list[dict]:
    """계획(choices)대로 실행할 action 목록. 인자는 데이터에서 계산한 값."""
    return [{"action": a["action"], "slot": a.get("slot"), "args": canonical_args(task, world, a, choices)}
            for a in task.get("actions") or []]


def action_defs(task: dict, name: str) -> list[dict]:
    return [a for a in task.get("actions") or [] if a.get("action") == name]


def find_action_def(task: dict, world: World, name: str, args: dict, choices: dict) -> Optional[dict]:
    """act(name, args)가 어느 action 정의(슬롯)에 해당하는지. 같은 이름이 슬롯마다 있으면 인자의 id로 가린다."""
    defs = action_defs(task, name)
    if len(defs) <= 1:
        return defs[0] if defs else None
    args = args if isinstance(args, dict) else {}
    for d in defs:
        coll = (slot_def(task, d.get("slot")) or {}).get("collection")
        for k, spec in (d.get("args") or {}).items():
            if isinstance(spec, dict) and spec.get("ref") == "id" and str(args.get(k)) in world.colls.get(coll, []):
                return d
    for d in defs:                                   # id 인자가 없으면 계획의 선택과 맞는 것
        item = world.get(choices.get(d.get("slot")))
        if item is not None:
            ref_vals = {k: arg_value(task, world, s, item, choices) for k, s in (d.get("args") or {}).items()
                        if isinstance(s, dict) and "ref" in s}
            if ref_vals and all(args.get(k) == v for k, v in ref_vals.items()):
                return d
    return defs[0]


def act_item(task: dict, world: World, adef: dict, args: dict, choices: dict) -> Optional[dict]:
    """실행이 가리키는 항목: id 인자가 있으면 그 항목, 없으면 계획에서 그 슬롯에 고른 항목."""
    args = args if isinstance(args, dict) else {}
    for k, spec in (adef.get("args") or {}).items():
        if isinstance(spec, dict) and spec.get("ref") == "id":
            it = world.get(args.get(k))
            if it is not None:
                return it
    return world.get(choices.get(adef.get("slot")))


def contracts_for(task: dict, action: str) -> list[dict]:
    return [c for c in task.get("contracts") or [] if c.get("action") == action]


def resolve(spec: Any, item: Optional[dict]) -> Any:
    if isinstance(spec, dict):
        if "ref" in spec:
            v = value(item, spec["ref"])
            if "times" in spec and is_num(v):
                v = num(v * spec["times"])
            return v
        if "const" in spec:
            return spec["const"]
    return spec


def contract_target(contract: dict, world: World, item: Optional[dict]) -> tuple[Optional[str], Optional[dict]]:
    tid = contract.get("id")
    if tid is None:
        return (item["id"] if item else None), item
    if isinstance(tid, dict):
        tid = resolve(tid, item)
        if tid is MISSING:
            return None, None
    return str(tid), world.get(tid)


def contract_deps(contract: dict, world: World, item: Optional[dict]) -> tuple[list[str], list[str]]:
    """계약이 기대는 (항목 id 목록, 컬렉션 목록)."""
    if contract.get("type") == "absent":
        return [], [contract.get("collection")]
    tid, _ = contract_target(contract, world, item)
    return ([tid] if tid else []), []


def check_contract(contract: dict, world: World, monday: World, item: Optional[dict]) -> tuple[bool, str]:
    """(지켜짐, 근거). item은 실행이 가리키는 항목(ref를 풀 때 씀)."""
    typ = contract.get("type")
    if typ == "absent":
        want = {k: resolve(s, item) for k, s in (contract.get("match") or {}).items()}
        hits = [it["id"] for it in world.items_in(contract.get("collection"))
                if all(value(it, k) == v for k, v in want.items())]
        if hits:
            return False, f"{contract.get('collection')}에 {', '.join(hits)} 있음"
        return True, ""
    tid, target = contract_target(contract, world, item)
    field = contract.get("field")
    if target is None:
        return False, f"{tid} 없음"
    cur = value(target, field)
    if typ == "equals":
        if cur != contract.get("value"):
            return False, f"{tid}.{field}={fmt(cur)} (기대 {fmt(contract.get('value'))})"
        return True, ""
    if typ == "unchanged":
        before = value(monday.get(tid), field)
        if cur != before:
            return False, f"{tid}.{field} {fmt(before)} -> {fmt(cur)}"
        return True, ""
    return False, f"모르는 계약 종류 {typ}"


# ---------------------------------------------------------------------------------------------
# 도구 설명에 쓰는 요약
# ---------------------------------------------------------------------------------------------
def describe_arg(spec: Any) -> str:
    if not isinstance(spec, dict):
        return fmt(spec)
    if "ref" in spec:
        s = spec["ref"]
        return f"{s} x {fmt(spec['times'])}" if "times" in spec else s
    if "const" in spec:
        return fmt(spec["const"])
    if spec.get("total"):
        return "예산 총액"
    if "text" in spec:
        s = str(spec["text"])
        return f"{s}({spec['max_len_ref']} 글자 이하)" if spec.get("max_len_ref") else s
    return "?"


def describe_actions(task: dict) -> str:
    out, seen = [], set()
    for a in task.get("actions") or []:
        key = (a.get("action"), a.get("slot"))
        if key in seen:
            continue
        seen.add(key)
        args = ", ".join(f"{k}={describe_arg(s)}" for k, s in (a.get("args") or {}).items())
        out.append(f"{a.get('action')}: {a.get('slot')} 슬롯, 인자 {args}")
    return " / ".join(out)
