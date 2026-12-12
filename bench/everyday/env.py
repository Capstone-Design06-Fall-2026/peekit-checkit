"""Everyday benchmark fixtures: the world model, its changes per case, and the source view PeekIt reads.

A task file holds the user's request, the Monday data, the tool interface (slot names and action arguments)
and the cases with their answers. It may also hold text documents (Markdown, read whole by name). It holds no rules: PeekIt's preprocessing has to find the conditions,
argument bindings, budget and contracts from the request, the plan and the data, like in real use.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from typing import Any, Optional

from peekit_checkit.core.sources import PeekResult, SourceSnapshot

HERE = os.path.dirname(os.path.abspath(__file__))
TASKS_DIR = os.environ.get("CHECKIT_TASKS_DIR") or os.path.join(HERE, "tasks")
VERDICTS = ("KEEP", "REFRESH", "REPLAN", "BLOCK")
CASE_VERDICT = {1: "KEEP", 2: "KEEP", 3: "KEEP", 4: "REFRESH", 5: "REPLAN", 6: "BLOCK"}
SCHEME = "everyday://"


def get_case(task: dict, case: int) -> dict:
    for c in task.get("cases", []):
        if c.get("case") == case:
            return c
    raise KeyError(f"{task.get('task_id')}: case {case} 없음")


class World:
    """항목 = {"id", "collection", "fields", "detail", "version"}. 월요일 버전은 모두 1.

    changes를 적용하면 바뀐 항목(set, detail)은 버전이 1 오른다(연산이 여러 개여도 한 번).
    add로 새로 생긴 항목은 버전 1, remove된 항목은 사라진다. 컬렉션도 안에서 무엇이든 바뀌면 버전이 1 오른다.
    문서 = {"id", "label", "text", "version"}. doc 연산(글의 old 부분을 new로)으로 바뀌면 버전이 1 오른다.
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
        self.docs = {name: {"id": name, "label": d.get("label") or name, "text": d["text"], "version": 1}
                     for name, d in (task.get("documents") or {}).items()}
        self.touched_docs: set[str] = set()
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
        for name in self.touched_docs:
            self.docs[name]["version"] += 1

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
        if op == "doc":
            d = self.docs.get(ch.get("doc"))
            if d is None:
                raise KeyError(f"changes의 doc: 없는 문서 {ch.get('doc')}")
            if d["text"].count(ch["old"]) != 1:
                raise ValueError(f"changes의 doc: {ch['doc']}에 바꿀 글이 한 번만 나와야 함: {ch['old']!r}")
            d["text"] = d["text"].replace(ch["old"], ch["new"])
            self.touched_docs.add(ch["doc"])
            return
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

    def get(self, iid: Any) -> Optional[dict]:
        if iid is None:
            return None
        return self.items.get(str(iid))

    def doc(self, name: Any) -> Optional[dict]:
        return self.docs.get(str(name)) if name is not None else None

    def items_in(self, cname: str) -> list[dict]:
        return [self.items[i] for i in self.colls.get(cname, [])]

    def changed_ids(self) -> set[str]:
        """월요일에 있던 항목과 문서 가운데 버전이 오르거나 사라진 것 (방법 4의 바뀐 항목)."""
        return {i for i in self.bumped if i not in self.added} | set(self.removed) | self.touched_docs


# ---------------------------------------------------------------------------------------------
# PeekIt이 읽는 소스: 항목 everyday://item/<id>, 컬렉션 everyday://collection/<이름>, 문서 everyday://doc/<이름>
# ---------------------------------------------------------------------------------------------
KINDS = ("item", "collection", "doc")


def item_uri(iid: str) -> str:
    return f"{SCHEME}item/{iid}"


def collection_uri(cname: str) -> str:
    return f"{SCHEME}collection/{cname}"


def doc_uri(name: str) -> str:
    return f"{SCHEME}doc/{name}"


def item_doc(it: dict) -> dict:
    return {"id": it["id"], "collection": it["collection"], "fields": it["fields"], "detail": it["detail"]}


class EverydaySource:
    """One world (Monday or a case) as PeekIt sources. An item's version is its world version."""
    schemes = ("everyday",)

    def __init__(self, world: World):
        self.world = world

    def _parse(self, uri: str) -> tuple[str, str]:
        if not uri.startswith(SCHEME):
            raise ValueError(f"everyday 소스가 아닙니다: {uri}")
        kind, _, key = uri[len(SCHEME):].partition("/")
        if kind not in KINDS or not key or "/" in key:
            raise ValueError(f"everyday 소스는 {SCHEME}item/<id>, {SCHEME}collection/<이름>, {SCHEME}doc/<이름>입니다: {uri}")
        return kind, key

    def normalize(self, uri: str) -> str:
        kind, key = self._parse(uri)
        return f"{SCHEME}{kind}/{key}"

    def peek(self, uri: str) -> PeekResult:
        kind, key = self._parse(uri)
        if kind == "item":
            it = self.world.get(key)
            return PeekResult("ok", f"v{it['version']}") if it else PeekResult("missing")
        if kind == "doc":
            d = self.world.doc(key)
            return PeekResult("ok", f"v{d['version']}") if d else PeekResult("missing")
        if key not in self.world.colls:
            return PeekResult("missing")
        return PeekResult("ok", f"v{self.world.coll_version[key]}")

    def read(self, uri: str) -> SourceSnapshot:
        kind, key = self._parse(uri)
        if kind == "doc":
            d = self.world.doc(key)
            if d is None:
                raise ValueError(f"없는 문서: {key}")
            return SourceSnapshot(uri=doc_uri(key), version=f"v{d['version']}", data=d["text"].encode("utf-8"),
                                  content_type="text/markdown")
        if kind == "item":
            it = self.world.get(key)
            if it is None:
                raise ValueError(f"없는 항목: {key}")
            doc, version = item_doc(it), it["version"]
        else:
            if key not in self.world.colls:
                raise ValueError(f"없는 컬렉션: {key}")
            doc = [{"id": it["id"], "fields": it["fields"]} for it in self.world.items_in(key)]
            version = self.world.coll_version[key]
        data = json.dumps(doc, ensure_ascii=False).encode("utf-8")
        return SourceSnapshot(uri=f"{SCHEME}{kind}/{key}", version=f"v{version}", data=data,
                              content_type="application/json")

    def observe(self, uri: str, content: str | None) -> str | None:
        return None


def label(uri: str) -> str:
    """How PeekIt's text names a source to the agent: the item id, or the collection name."""
    if uri.startswith(f"{SCHEME}collection/"):
        return f"{uri.rsplit('/', 1)[-1]}(컬렉션)"
    if uri.startswith(f"{SCHEME}doc/"):
        return f"{uri.rsplit('/', 1)[-1]}(문서)"
    return uri.rsplit("/", 1)[-1] if uri.startswith(SCHEME) else uri


# ---------------------------------------------------------------------------------------------
# 도구 설명에 쓰는 인터페이스
# ---------------------------------------------------------------------------------------------
def describe_actions(task: dict) -> str:
    out, seen = [], set()
    for a in task.get("actions") or []:
        key = (a.get("action"), a.get("slot"))
        if key in seen:
            continue
        seen.add(key)
        args = ", ".join(f"{k}={v}" for k, v in (a.get("args") or {}).items())
        out.append(f"{a.get('action')}: {a.get('slot')} 슬롯, 인자 {args}")
    return " / ".join(out)


def action_names(task: dict) -> list[str]:
    return sorted({a["action"] for a in task.get("actions") or []})


def action_args(task: dict, name: str) -> list[str]:
    out: list[str] = []
    for a in task.get("actions") or []:
        if a.get("action") == name:
            out += [k for k in a.get("args") or {} if k not in out]
    return out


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
OPTIONAL_PLAN_KEYS = ("documents", "run_date")   # run_date는 등록과 판정의 오늘 날짜라 1회차 등록을 정한다


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def plan_hash(task: dict) -> str:
    """1회차 상태를 정하는 부분(요청, 월요일 데이터, 슬롯, action, expected_plan)의 해시.
    경우의 changes나 answer만 고치면 바뀌지 않으므로 1회차를 다시 돌리지 않아도 된다."""
    part = {k: task.get(k) for k in PLAN_KEYS}
    part.update({k: task[k] for k in OPTIONAL_PLAN_KEYS if k in task})     # 문서가 없는 작업의 해시는 그대로
    return _sha(part)


def world_hash(task: dict, case: int) -> str:
    """2회차 실행 하나를 정하는 부분(1회차 부분, 그 경우의 changes)의 해시. answer는 빠진다
    (answer만 고쳤으면 run.py regrade로 다시 채점한다)."""
    return _sha({"plan": plan_hash(task), "changes": get_case(task, case).get("changes")})


def list_tasks(include_hidden: bool = False) -> list[str]:
    """tasks/*.json의 작업 id. 이름이 _로 시작하는 것(_smoke 등)은 include_hidden일 때만."""
    if not os.path.isdir(TASKS_DIR):
        return []
    out = []
    for name in sorted(os.listdir(TASKS_DIR)):
        if name.endswith(".json") and (include_hidden or not name.startswith("_")):
            out.append(name[:-5])
    return out
