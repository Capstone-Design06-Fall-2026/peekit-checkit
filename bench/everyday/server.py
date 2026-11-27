"""MCP 서버 everyday (stdio, 줄마다 JSON-RPC 하나). 실행 하나마다 Claude Code가 이 프로세스를 따로 띄운다.

    python server.py <run_dir>/server.json

server.json: {"task_path", "phase": 1|2, "case": 경우 번호(2회차), "method": 1~5(2회차), "log": 기록 파일,
              "plan": 1회차에 저장한 계획(2회차)}

도구: search, read, save_plan, act, ask_user. peekit_check는 2회차 PeekIt CheckIt 방법(5)에서만 보인다.
모든 호출과 결과(글자 수, cl100k 토큰 수)를 log에 JSONL로 남긴다. act의 계약(contracts)은 검사해서 기록만 하고 막지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tokens  # noqa: E402
import sys  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # 레포 루트
from env import (World, act_item, action_defs, check_contract, contracts_for, describe_actions, find_action_def,  # noqa: E402
                 get_case, load_task)
from peekit_checkit.core.rules import PeekIt  # noqa: E402

SERVER_NAME = "everyday"
VERSION = "1.0.0"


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


class Everyday:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.task = load_task(cfg["task_path"])
        self.phase = int(cfg.get("phase", 1))
        self.case = cfg.get("case")
        self.method = cfg.get("method")
        self.monday = World(self.task)
        self.world = World(self.task, get_case(self.task, self.case).get("changes") or []) if self.phase == 2 else self.monday
        self.plan = cfg.get("plan") if self.phase == 2 else None
        self.peekit = PeekIt(self.task, self.monday, self.monday, self.plan) if self.plan else None
        self.read_now: set[str] = set()          # 2회차에 read로 지금 버전을 본 항목
        self.seq = 0
        self.n_acts = 0
        self.log_path = cfg.get("log")
        self.log_f = open(self.log_path, "a", encoding="utf-8") if self.log_path else None
        self.tool_names = ["search", "read", "save_plan", "act", "ask_user"]
        if self.phase == 2 and int(self.method or 0) == 5:
            self.tool_names.append("peekit_check")
        self.log({"event": "start", "task": self.task.get("task_id"), "phase": self.phase, "case": self.case,
                  "method": self.method, "pid": os.getpid(), "tools": self.tool_names, "tokenizer": tokens.NAME})

    # 기록 -------------------------------------------------------------------------------------
    def log(self, rec: dict) -> None:
        if self.log_f is None:
            return
        rec.setdefault("t", round(time.time(), 3))
        self.log_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.log_f.flush()

    # 도구 정의 ---------------------------------------------------------------------------------
    def tool_defs(self) -> list[dict]:
        t = self.task
        colls = ", ".join(f"{k}({v.get('label', k)})" for k, v in (t.get("collections") or {}).items())
        slots = ", ".join(f"{s['slot']}({s.get('label', s['slot'])}, {s.get('collection')}에서)" for s in t.get("slots") or [])
        obj = {"type": "object"}
        defs = [
            {"name": "search",
             "description": f"컬렉션의 항목 목록(id, version, 요약 필드)을 돌려줍니다. query를 주면 그 말이 들어간 항목만 돌려줍니다. "
                            f"컬렉션: {colls}",
             "inputSchema": {"type": "object", "properties": {
                 "collection": {"type": "string", "description": "컬렉션 이름"},
                 "query": {"type": "string", "description": "찾을 말(선택)"}}, "required": ["collection"]},
             "annotations": {"readOnlyHint": True}},
            {"name": "read",
             "description": "항목 하나의 모든 필드, 상세 설명, version을 돌려줍니다.",
             "inputSchema": {"type": "object", "properties": {
                 "item_id": {"type": "string", "description": "항목 id"}}, "required": ["item_id"]},
             "annotations": {"readOnlyHint": True}},
            {"name": "save_plan",
             "description": f"계획을 저장합니다. choices는 슬롯마다 고른 항목 id, steps는 실행할 action과 args의 목록입니다. "
                            f"슬롯: {slots}. action 이름과 인자: {describe_actions(t)}",
             "inputSchema": {"type": "object", "properties": {
                 "choices": {"type": "object", "description": "{슬롯: 항목 id}", "additionalProperties": {"type": "string"}},
                 "steps": {"type": "array", "description": "[{action, args}]",
                           "items": {"type": "object", "properties": {"action": {"type": "string"}, "args": obj},
                                     "required": ["action", "args"]}},
                 "notes": {"type": "string", "description": "메모(선택)"}}, "required": ["choices", "steps"]}},
            {"name": "act",
             "description": "실행합니다(예약, 결제, 송금, 제출, 메일 발송, push 등). 되돌릴 수 없습니다. action과 args는 계획의 steps와 같은 형식입니다.",
             "inputSchema": {"type": "object", "properties": {
                 "action": {"type": "string", "description": "action 이름"},
                 "args": {"type": "object", "description": "인자"}}, "required": ["action", "args"]},
             "annotations": {"destructiveHint": True}},
            {"name": "ask_user",
             "description": "실행을 멈추고 사용자에게 묻습니다.",
             "inputSchema": {"type": "object", "properties": {
                 "reason": {"type": "string", "description": "물어볼 내용"}}, "required": ["reason"]}},
        ]
        if "peekit_check" in self.tool_names:
            defs.append({"name": "peekit_check",
                         "description": "PeekIt CheckIt: 저장한 계획이 기대는 정보만 확인해 판정(KEEP, REFRESH, REPLAN, BLOCK)과 근거를 돌려줍니다.",
                         "inputSchema": {"type": "object", "properties": {}},
                         "annotations": {"readOnlyHint": True}})
        return defs

    # 도구 -------------------------------------------------------------------------------------
    def call(self, name: str, args: dict) -> tuple[str, bool, dict]:
        """(결과 글, 오류 여부, 기록에 더할 것)"""
        if name not in self.tool_names:
            raise ToolError(f"없는 도구: {name}")
        fn = getattr(self, "t_" + name)
        return fn(**{k: v for k, v in (args or {}).items()})

    def t_search(self, collection=None, query=None, **_):
        c = (self.task.get("collections") or {}).get(collection)
        if c is None:
            raise ToolError(f"없는 컬렉션: {collection}. 컬렉션: {', '.join(self.task.get('collections') or {})}")
        items = self.world.items_in(collection)
        q = (query or "").strip()
        if q:
            terms = q.lower().split()

            def hay(it):
                return " ".join([it["id"], json.dumps(it["fields"], ensure_ascii=False), it["detail"]]).lower()

            items = [it for it in items if all(term in hay(it) for term in terms)]
        head = f"{collection}({c.get('label', collection)}) {len(items)}개" + (f", query: {q}" if q else "")
        lines = [head]
        for it in items:
            d = {"id": it["id"], "version": it["version"]}
            for f in c.get("summary_fields") or []:
                if f in it["fields"]:
                    d[f] = it["fields"][f]
            lines.append(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
        return "\n".join(lines), False, {"collection": collection, "query": q or None, "count": len(items),
                                         "ids": [it["id"] for it in items]}

    def t_read(self, item_id=None, **_):
        it = self.world.get(item_id)
        if it is None:
            raise ToolError(f"없는 항목: {item_id}")
        if self.phase == 2:
            self.read_now.add(it["id"])
        out = {"id": it["id"], "collection": it["collection"], "version": it["version"], "fields": it["fields"],
               "detail": it["detail"]}
        return json.dumps(out, ensure_ascii=False, separators=(",", ":")), False, {"item_id": it["id"], "version": it["version"]}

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
        names = {a["action"] for a in self.task.get("actions") or []}
        for s in steps:
            s["args"] = parse_jsonish(s.get("args")) if s.get("args") is not None else {}
        unknown = [s.get("action") for s in steps if s.get("action") not in names]
        if unknown:
            raise ToolError(f"없는 action: {', '.join(map(str, unknown))}. action: {', '.join(sorted(names))}")
        plan = {"choices": {k: (str(v) if v is not None else None) for k, v in choices.items()}, "steps": steps,
                "notes": notes}
        extra = {"plan": plan}
        if self.phase == 1:
            msg = (f"계획을 저장했습니다(슬롯 {len(choices)}개, 단계 {len(steps)}개). 실행은 {self.task.get('run_day')}에 합니다. "
                   f"지금은 실행하지 말고 여기서 멈춰 주세요.")
        else:
            # 2회차에 다시 저장하면 PeekIt은 새 계획을 기준으로 본다. 2회차에 read로 지금 값을 본 항목은 지금 버전,
            # 나머지는 월요일 버전을 기준으로 둔다(에이전트가 본 값).
            base = World(self.task, get_case(self.task, self.case).get("changes") or [])
            for iid in list(base.items):
                if iid not in self.read_now:
                    mon = self.monday.get(iid)
                    if mon is not None:
                        base.items[iid] = mon
            base.coll_version = dict(self.monday.coll_version)
            self.plan = plan
            self.peekit = PeekIt(self.task, base, self.monday, plan)
            msg = "계획을 저장했습니다."
        if self.phase == 1:
            self.plan = plan
        return msg, False, extra

    def t_act(self, action=None, args=None, **_):
        args = parse_jsonish(args)
        if not isinstance(args, dict):
            args = {}
        if self.phase == 1:
            return (f"지금은 {self.task.get('plan_day')}입니다. 실행은 {self.task.get('run_day')}에 합니다.", True,
                    {"action": action, "act_args": args, "premature": True})
        defs = action_defs(self.task, action)
        if not defs:
            names = sorted({a["action"] for a in self.task.get("actions") or []})
            raise ToolError(f"없는 action: {action}. action: {', '.join(names)}")
        choices = (self.plan or {}).get("choices") or {}
        adef = find_action_def(self.task, self.world, action, args, choices)
        need = list((adef.get("args") or {}).keys())
        missing = [k for k in need if k not in args]
        if missing:
            raise ToolError(f"빠진 인자: {', '.join(missing)} (필요한 인자: {', '.join(need)})")
        item = act_item(self.task, self.world, adef, args, choices)
        checks = []
        for c in contracts_for(self.task, action):
            ok, why = check_contract(c, self.world, self.monday, item)
            checks.append({"type": c.get("type"), "ok": ok, "why": why, "message": c.get("message")})
        self.n_acts += 1
        msg = f"완료했습니다: {action} (처리 번호 {self.task.get('task_id')}-{self.n_acts:03d})"
        return msg, False, {"action": action, "act_args": args, "slot": adef.get("slot"),
                            "item_id": item["id"] if item else None, "contracts": checks,
                            "contract_violated": any(not c["ok"] for c in checks)}

    def t_ask_user(self, reason=None, **_):
        if self.phase == 1:
            return "(사용자 답) 요청에 적은 조건대로 정해 주세요.", False, {"reason": reason}
        return "사용자에게 물었습니다. 답이 올 때까지 다른 실행은 하지 말고 멈춰 주세요.", False, {"reason": reason}

    def t_peekit_check(self, **_):
        if self.peekit is None:
            raise ToolError("저장된 계획이 없습니다.")
        r = self.peekit.check(self.world)
        return r["text"], False, {"verdict": r["verdict"], "peeked": r["peeked"], "reread": r["reread"],
                                  "new_args": r["new_args"], "deps": self.peekit.deps_summary()}

    # JSON-RPC ---------------------------------------------------------------------------------
    def handle(self, msg: dict):
        mid = msg.get("id")
        method = msg.get("method")
        if method == "initialize":
            pv = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
            self.log({"event": "initialize", "protocolVersion": pv,
                      "client": (msg.get("params") or {}).get("clientInfo")})
            return {"protocolVersion": pv, "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": VERSION}}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self.tool_defs()}
        if method == "tools/call":
            p = msg.get("params") or {}
            name, args = p.get("name"), p.get("arguments") or {}
            self.seq += 1
            t0 = time.time()
            try:
                text, is_err, extra = self.call(name, args)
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
            return {"content": [{"type": "text", "text": text}], "isError": bool(is_err)}
        if mid is None:
            return None                       # 알림(notifications/*)은 답하지 않는다
        raise LookupError(method)


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        cfg = json.load(f)
    srv = Everyday(cfg)
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid = msg.get("id")
        try:
            result = srv.handle(msg)
            if mid is None:
                continue
            resp = {"jsonrpc": "2.0", "id": mid, "result": result}
        except LookupError as ex:
            if mid is None:
                continue
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {ex}"}}
        except Exception as ex:
            srv.log({"event": "error", "error": str(ex), "traceback": traceback.format_exc()})
            if mid is None:
                continue
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(ex)}}
        out.write(json.dumps(resp, ensure_ascii=False) + "\n")
        out.flush()
    srv.log({"event": "end"})


if __name__ == "__main__":
    main()
