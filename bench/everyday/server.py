"""에이전트가 쓰는 도구 환경 everyday. 실행 하나마다 Everyday 하나를 run.py와 같은 프로세스 안에 만든다.

도구: search, read, save_plan, act, ask_user. peekit_check는 2회차 PeekIt CheckIt 방법(5, 7)에서만 보인다.
방법 7은 판정과 등록이 5와 같고, peekit_check의 글만 제품(0.8.2)이 주는 만큼으로 줄인다(plain_text).
tool_defs()는 모든 도구의 정의를 늘 같은 순서와 글로 돌려주고, 이번 실행에 보이는 도구는 tool_names다. 대화 중간에 도구
목록이 바뀌면 앞선 생각(thinking) 블록이 무효가 되므로, 주 에이전트는 peekit_check를 1회차부터 숨긴 채 선언해 두고
방법 5에서 보이게 한다(agent.py).
모든 호출과 결과(글자 수, cl100k 토큰 수)를 log에 JSONL로 남긴다.

PeekIt은 실제 사용과 같은 입력을 받는다: 사용자의 요청, 저장한 계획, 에이전트가 읽은 소스(search한 컬렉션과 read한
항목이나 문서의 내용과 버전), 도구 인터페이스. 규칙은 작업 파일에 없고 전처리(내부 LLM)가 만든다.
- 1회차 계획의 전처리는 1회차가 끝난 뒤 run.py가 preprocess()로 한 번 한다. 1회차 도구 응답에는 PeekIt이 드러나지 않는다
  (1회차는 다섯 방법이 함께 쓰므로).
- 2회차 방법 5에서 계획을 다시 저장하면 그 자리에서 다시 전처리한다.
"""
from __future__ import annotations

import json
import os
import re
import time
import traceback

import tokens
from env import (EverydaySource, World, action_args, action_names, collection_uri, describe_actions, doc_uri,
                 get_case, item_uri, label, load_task)
from peekit_checkit.core import engine
from peekit_checkit.core.preprocess import PlanInput, preprocess
from peekit_checkit.core.sources import SourceRegistry

BASE_TOOLS = ["search", "read", "save_plan", "act", "ask_user"]
PEEKIT_METHODS = (5, 7)
# 판정에 쓰는 오늘 날짜. 조건의 "$today"는 이 날짜로 풀린다. 날짜가 판정에 쓰이는 작업(데이터에 ISO 날짜가 있음)은
# 작업 파일의 run_date(실행하는 날)를 쓰고, 나머지는 이 날짜를 쓴다. 비우면 엔진이 실제 오늘 날짜를 써서, 같은 실행도
# 돌린 날에 따라 판정이 달라진다.
DEFAULT_TODAY = "2026-11-20"
# 내부 LLM 호출이 API 오류로 끝난 전처리. 답이 잘못된 것(거절, 잘림, JSON 아님)은 제품의 실패라 여기 들지 않는다.
API_ERROR = re.compile(r"내부 LLM 호출 실패: (\w*(?:Error|Exception|Timeout))\b")
LATE_TOOLS = ["peekit_check"]     # 2회차 방법 5에서만 보이는 도구. 정의는 처음부터 함께 둔다(agent.py가 숨겨 두었다가 보임)


def parse_jsonish(x):
    """모델이 객체 대신 JSON 글자를 넘기는 경우가 있어 한 번 풀어 본다."""
    if isinstance(x, str):
        s = x.strip()
        if s[:1] in "{[":
            try:
                return json.loads(s)
            except ValueError:
                return x
    return x


class ToolError(Exception):
    pass


def llm_api_error(pre) -> str | None:
    """전처리가 내부 LLM의 API 오류(속도 제한, 과부하, 연결, 잔액 부족)로 등록을 못 했으면 그 오류. 실험 장치의 실패라
    그 등록으로 판정하지 않는다."""
    if pre.ok:
        return None
    return next((e for e in pre.errors if API_ERROR.search(e)), None)


def plain_text(result: dict) -> str:
    """방법 7의 peekit_check 글. 제품(0.8.2)은 실행을 막을 때 "PeekIt <판정>."과 peekit_status를 보라는 안내만 주고,
    peekit_status(include_pending)는 바뀐 위치(소스와 필드 경로)만 준다. 그만큼만 알려 주고 이유, 새 값, 할 일은 뺀다."""
    lines = [f"판정: {result['verdict']}"]
    places = []
    for f in result["findings"]:
        place = f"{label(f['source'])}{f.get('path') or ''}" if f.get("source") else ""
        if place and place not in places:
            places.append(place)
    if places:
        lines.append("바뀐 곳: " + ", ".join(places))
    if result["verdict"] != "KEEP":
        lines.append("바뀐 곳을 read로 다시 읽은 뒤 다시 시도해 주세요.")
    return "\n".join(lines)


def core_plan(plan: dict) -> dict:
    """도구에 저장한 계획을 PeekIt의 계획으로: 선택은 항목 소스로 적는다."""
    choices = {slot: item_uri(iid) for slot, iid in (plan.get("choices") or {}).items() if iid}
    return {"choices": choices, "steps": plan.get("steps") or []}


def interface(task: dict) -> list[dict]:
    """에이전트의 도구 설명에 나오는 action 인터페이스 (전처리에도 같은 것을 준다)."""
    out, seen = [], set()
    for a in task.get("actions") or []:
        if a["action"] in seen:
            continue
        seen.add(a["action"])
        out.append({"action": a["action"], "slot": a.get("slot"), "label": a.get("label"), "args": a.get("args") or {}})
    return out


def sources_context(task: dict) -> str:
    """에이전트의 search 도구가 보여 주는 컬렉션과 슬롯을 소스 주소로 적은 것."""
    lines = ["Sources: an item is everyday://item/<id> with content {id, collection, fields, detail}; a collection is "
             "everyday://collection/<name> with content [{id, fields}] listing every item in it. In both, a field of an "
             "item is at /fields/<name> (in a collection, relative to one element). To refer to one item of a "
             "collection, use its item uri (everyday://item/<id>), even if the agent did not read it; positions in a "
             "collection shift when items are added.",
             "Collections the agent can search:"]
    for cname, c in (task.get("collections") or {}).items():
        fields = sorted({k for it in c.get("items") or [] for k in (it.get("fields") or {})})
        lines.append(f"- {collection_uri(cname)} ({c.get('label', cname)}): fields {', '.join(fields)}")
    docs = task.get("documents") or {}
    if docs:
        lines.append("Documents the agent can read (plain text, not JSON): "
                     + ", ".join(f"{doc_uri(name)} ({d.get('label', name)})" for name, d in docs.items()))
    slots = ", ".join(f"{s['slot']} from {collection_uri(s['collection'])}" for s in task.get("slots") or [])
    lines.append(f"Plan slots (plan.choices): {slots}")
    return "\n".join(lines)


class Everyday:
    def __init__(self, task_path: str, phase: int = 1, *, case: int | None = None, method: int | None = None,
                 plan: dict | None = None, registration: dict | None = None, observed: list[str] = (),
                 llm=None, log: str | None = None):
        self.task = load_task(task_path)
        self.phase, self.case, self.method = phase, case, method
        self.monday = World(self.task)
        self.world = World(self.task, get_case(self.task, case).get("changes") or []) if phase == 2 else self.monday
        self.registry = SourceRegistry([EverydaySource(self.world)])
        # 에이전트가 본 소스. 2회차에는 1회차에 본 것(월요일 버전)에서 시작하고, 2회차에 다시 본 것은 지금 버전으로 바뀐다.
        monday = EverydaySource(self.monday)
        self.observed = {uri: monday.read(uri) for uri in observed}
        self.plan = plan
        self.registration = registration
        self.llm = llm
        self.today = self.task.get("run_date") or DEFAULT_TODAY
        self.internal_usage: list[dict] = []
        self.api_errors: list[str] = []      # 2회차 다시 저장에서 내부 LLM이 API 오류로 끝난 것 (run.py가 실행을 오류로 뺌)
        self.seq = 0
        self.n_acts = 0
        self.log_f = open(log, "a", encoding="utf-8") if log else None
        self.tool_names = list(BASE_TOOLS)
        if phase == 2 and method in PEEKIT_METHODS:
            self.tool_names.append("peekit_check")
        self.log({"event": "start", "task": self.task.get("task_id"), "phase": phase, "case": case, "method": method,
                  "pid": os.getpid(), "tools": self.tool_names, "tokenizer": tokens.NAME})

    def close(self) -> None:
        if self.log_f:
            self.log({"event": "end"})
            self.log_f.close()
            self.log_f = None

    # 기록 -------------------------------------------------------------------------------------
    def log(self, rec: dict) -> None:
        if self.log_f is None:
            return
        rec.setdefault("t", round(time.time(), 3))
        self.log_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.log_f.flush()

    # 도구 정의 ---------------------------------------------------------------------------------
    def tool_defs(self) -> list[dict]:
        """모든 도구의 정의 (보이는 도구만이 아님)."""
        t = self.task
        colls = ", ".join(f"{k}({v.get('label', k)})" for k, v in (t.get("collections") or {}).items())
        slots = ", ".join(f"{s['slot']}({s.get('label', s['slot'])}, {s.get('collection')}에서)" for s in t.get("slots") or [])
        docs = ", ".join(f"{k}({v.get('label', k)})" for k, v in (t.get("documents") or {}).items())
        read_desc = "항목 하나의 모든 필드, 상세 설명, version을 돌려줍니다."
        if docs:      # 문서가 없는 작업의 도구 정의는 그대로 둔다
            read_desc += f" item_id에 문서 이름을 주면 그 문서의 본문과 version을 돌려줍니다. 문서: {docs}"
        defs = [
            {"name": "search",
             "description": f"컬렉션의 항목 목록(id, version, 요약 필드)을 돌려줍니다. query를 주면 그 말이 들어간 항목만 돌려줍니다. "
                            f"컬렉션: {colls}",
             "input_schema": {"type": "object", "properties": {
                 "collection": {"type": "string", "description": "컬렉션 이름"},
                 "query": {"type": "string", "description": "찾을 말(선택)"}}, "required": ["collection"]}},
            {"name": "read",
             "description": read_desc,
             "input_schema": {"type": "object", "properties": {
                 "item_id": {"type": "string", "description": "항목 id"}}, "required": ["item_id"]}},
            {"name": "save_plan",
             "description": f"계획을 저장합니다. choices는 슬롯마다 고른 항목 id, steps는 실행할 action과 args의 목록입니다. "
                            f"슬롯: {slots}. action 이름과 인자: {describe_actions(t)}",
             "input_schema": {"type": "object", "properties": {
                 "choices": {"type": "object", "description": "{슬롯: 항목 id}", "additionalProperties": {"type": "string"}},
                 "steps": {"type": "array", "description": "[{action, args}]",
                           "items": {"type": "object", "properties": {"action": {"type": "string"},
                                                                      "args": {"type": "object"}},
                                     "required": ["action", "args"]}},
                 "notes": {"type": "string", "description": "메모(선택)"}}, "required": ["choices", "steps"]}},
            {"name": "act",
             "description": "실행합니다(예약, 결제, 송금, 제출, 메일 발송, push 등). 되돌릴 수 없습니다. action과 args는 계획의 steps와 같은 형식입니다.",
             "input_schema": {"type": "object", "properties": {
                 "action": {"type": "string", "description": "action 이름"},
                 "args": {"type": "object", "description": "인자"}}, "required": ["action", "args"]}},
            {"name": "ask_user",
             "description": "실행을 멈추고 사용자에게 묻습니다.",
             "input_schema": {"type": "object", "properties": {
                 "reason": {"type": "string", "description": "물어볼 내용"}}, "required": ["reason"]}},
            {"name": "peekit_check",
             "description": "PeekIt CheckIt: 저장한 계획이 기대는 정보만 확인해 판정(KEEP, REFRESH, REPLAN, BLOCK)과 근거를 돌려줍니다.",
             "input_schema": {"type": "object", "properties": {}}},
        ]
        return defs

    # 호출 -------------------------------------------------------------------------------------
    def call(self, name: str, args: dict) -> tuple[str, bool]:
        """도구 하나를 부르고 기록한다. (결과 글, 오류 여부)"""
        self.seq += 1
        t0 = time.time()
        try:
            if name not in self.tool_names:
                raise ToolError(f"없는 도구: {name}")
            text, extra = getattr(self, "t_" + name)(**(args if isinstance(args, dict) else {}))
            is_err = False
        except ToolError as ex:
            text, is_err, extra = str(ex), True, {}
        except TypeError as ex:
            text, is_err, extra = f"인자가 맞지 않습니다: {ex}", True, {}
        except Exception as ex:  # 장치 오류도 기록하고 에이전트에는 오류로 돌려준다
            text, is_err, extra = f"서버 오류: {ex}", True, {"traceback": traceback.format_exc()}
        rec = {"event": "call", "seq": self.seq, "phase": self.phase, "tool": name, "input": args,
               "ok": not is_err, "result": text, "chars": len(text), "tokens": tokens.count(text),
               "ms": round((time.time() - t0) * 1000, 1)}
        rec.update(extra)
        self.log(rec)
        return text, is_err

    def t_search(self, collection=None, query=None, **_):
        c = (self.task.get("collections") or {}).get(collection)
        if c is None:
            raise ToolError(f"없는 컬렉션: {collection}. 컬렉션: {', '.join(self.task.get('collections') or {})}")
        self.observed[collection_uri(collection)] = self.registry.read(collection_uri(collection))
        items = self.world.items_in(collection)
        q = (query or "").strip()
        if q:
            terms = q.lower().split()

            def hay(it):
                return " ".join([it["id"], json.dumps(it["fields"], ensure_ascii=False), it["detail"]]).lower()

            items = [it for it in items if all(term in hay(it) for term in terms)]
        lines = [f"{collection}({c.get('label', collection)}) {len(items)}개" + (f", query: {q}" if q else "")]
        for it in items:
            d = {"id": it["id"], "version": it["version"]}
            for f in c.get("summary_fields") or []:
                if f in it["fields"]:
                    d[f] = it["fields"][f]
            lines.append(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
        return "\n".join(lines), {"collection": collection, "query": q or None, "count": len(items),
                                  "ids": [it["id"] for it in items]}

    def t_read(self, item_id=None, **_):
        d = self.world.doc(item_id)
        if d is not None:
            self.observed[doc_uri(d["id"])] = self.registry.read(doc_uri(d["id"]))
            text = f"문서 {d['id']}({d['label']}), version {d['version']}\n\n{d['text']}"
            return text, {"item_id": d["id"], "version": d["version"]}
        it = self.world.get(item_id)
        if it is None:
            raise ToolError(f"없는 항목: {item_id}")
        self.observed[item_uri(it["id"])] = self.registry.read(item_uri(it["id"]))
        out = {"id": it["id"], "collection": it["collection"], "version": it["version"], "fields": it["fields"],
               "detail": it["detail"]}
        return json.dumps(out, ensure_ascii=False, separators=(",", ":")), {"item_id": it["id"], "version": it["version"]}

    def t_save_plan(self, choices=None, steps=None, notes=None, **_):
        choices, steps = parse_jsonish(choices), parse_jsonish(steps)
        if not isinstance(choices, dict):
            raise ToolError("choices는 {슬롯: 항목 id} 객체여야 합니다.")
        slots = [s["slot"] for s in self.task.get("slots") or []]
        bad = [k for k in choices if k not in slots]
        if bad:
            raise ToolError(f"없는 슬롯: {', '.join(bad)}. 슬롯: {', '.join(slots)}")
        missing = [s for s in slots if not choices.get(s)]
        if missing and self.phase == 1:
            raise ToolError(f"빠진 슬롯: {', '.join(missing)}")
        if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
            raise ToolError("steps는 [{action, args}] 목록이어야 합니다.")
        for s in steps:
            s["args"] = parse_jsonish(s.get("args")) if s.get("args") is not None else {}
        names = set(action_names(self.task))
        unknown = [s.get("action") for s in steps if s.get("action") not in names]
        if unknown:
            raise ToolError(f"없는 action: {', '.join(map(str, unknown))}. action: {', '.join(sorted(names))}")
        self.plan = {"choices": {k: (str(v) if v is not None else None) for k, v in choices.items()}, "steps": steps,
                     "notes": notes}
        extra = {"plan": self.plan}
        if self.phase == 1:
            msg = (f"계획을 저장했습니다(슬롯 {len(choices)}개, 단계 {len(steps)}개). 실행은 {self.task.get('run_day')}에 합니다. "
                   f"지금은 실행하지 말고 여기서 멈춰 주세요.")
            return msg, extra
        msg = "계획을 저장했습니다."
        if self.method in PEEKIT_METHODS:
            out = self.preprocess()
            extra["registered"] = out.ok
            if not out.ok:
                msg += " PeekIt이 이 계획이 기대는 정보를 정리하지 못했습니다: " + "; ".join(out.errors)
        return msg, extra

    def t_act(self, action=None, args=None, **_):
        args = parse_jsonish(args)
        if not isinstance(args, dict):
            args = {}
        if self.phase == 1:
            raise ToolError(f"지금은 {self.task.get('plan_day')}입니다. 실행은 {self.task.get('run_day')}에 합니다.")
        if action not in action_names(self.task):
            raise ToolError(f"없는 action: {action}. action: {', '.join(action_names(self.task))}")
        need = action_args(self.task, action)
        missing = [k for k in need if k not in args]
        if missing:
            raise ToolError(f"빠진 인자: {', '.join(missing)} (필요한 인자: {', '.join(need)})")
        self.n_acts += 1
        msg = f"완료했습니다: {action} (처리 번호 {self.task.get('task_id')}-{self.n_acts:03d})"
        return msg, {"action": action, "act_args": args}

    def t_ask_user(self, reason=None, **_):
        if self.phase == 1:
            return "(사용자 답) 요청에 적은 조건대로 정해 주세요.", {"reason": reason}
        return "사용자에게 물었습니다. 답이 올 때까지 다른 실행은 하지 말고 멈춰 주세요.", {"reason": reason}

    def t_peekit_check(self, **_):
        if self.registration is None:
            raise ToolError("저장된 계획이 없습니다.")
        r = engine.check(self.registration, self.registry, today=self.today)
        text = plain_text(r) if self.method == 7 else engine.describe(r, label)
        return text, {"verdict": r["verdict"], "peeked": r["peeked"], "reread": r["reread"],
                      "new_args": r["new_args"], "findings": r["findings"]}

    # PeekIt 전처리 ------------------------------------------------------------------------------
    def plan_input(self) -> PlanInput:
        return PlanInput(request=self.task["request"], plan=core_plan(self.plan or {}),
                         observed=list(self.observed.values()), tools=interface(self.task),
                         context=sources_context(self.task))

    def preprocess(self):
        """지금 계획을 실제 사용과 같은 입력으로 전처리해 등록한다. 내부 LLM 사용량은 internal_usage에 모은다."""
        if self.plan is None:
            raise ToolError("저장된 계획이 없습니다.")
        t0 = time.time()
        out = preprocess(self.plan_input(), self.registry, self.llm, today=self.today)
        self.registration = out.registration
        self.internal_usage += out.usage
        api = llm_api_error(out)
        if api:
            self.api_errors.append(api)
        self.log({"event": "preprocess", "phase": self.phase, "ok": out.ok, "attempts": out.attempts,
                  "errors": out.errors, "warnings": out.warnings, "usage": out.usage, "api_error": api,
                  "today": self.today, "spec": out.registration.get("spec"), "ms": round((time.time() - t0) * 1000, 1)})
        return out
