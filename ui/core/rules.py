"""PeekIt CheckIt (SPEC.md 6절). answer는 보지 않는다.

의존관계는 save_plan에서 코드가 뽑는다: 고른 항목마다 require에 쓰인 필드, 실행 인자로 옮겨진 필드, 그 항목의 버전,
action마다 걸린 contracts, budget 총액.

check(world): 의존 항목의 버전을 먼저 보고(Peek), 바뀐 항목만 다시 읽어 require, budget, contracts, 인자 값을 다시
계산한다(Check). contracts 위반이나 바꿀 후보가 없으면 BLOCK, require나 budget 위반이면 REPLAN(깨진 슬롯과 이유,
조건을 만족하는 후보 id), 인자 값만 다르면 REFRESH(새 인자), 그 밖에는 KEEP. 가장 강한 판정 하나와 근거를 짧게 돌려준다.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from .world import (STRENGTH, World, budget_total, canonical_args, check_contract, choose_rule, candidates,
                      contract_deps, contracts_for, find_action_def, fmt, is_num, is_text_spec, rank, satisfies,
                      slot_def, value)

MAX_CANDS = 5


def same(a: Any, b: Any) -> bool:
    if is_num(a) and is_num(b):
        return abs(a - b) < 1e-9
    return a == b


def exec_line(verdict: str, replans: list[str]) -> str:
    """판정 문구 실험(SPEC 11절)의 실행 여부 줄. 근거는 이 판정이 이미 확인한 조건, 예산, 계약뿐이다."""
    if verdict == "BLOCK":
        return ("실행 여부: 조건에 맞는 선택지가 없거나 계약(중복, 덮어쓰기 등)을 어기게 되어 사용자가 맡긴 범위 밖임. "
                "실행하지 말고 ask_user로 물을 것.")
    if verdict == "REPLAN":
        pick = "후보는 요청의 고르는 기준 순이니 그 기준대로 고르고, " if any("조건을 만족하는 후보" in x for x in replans) else ""
        return ("실행 여부: 위 근거대로 다시 정하면 요청에서 정한 조건, 예산, 계약을 모두 지키므로 사용자가 맡긴 범위 안임. "
                f"{pick}사용자에게 다시 묻지 말고 실행할 것.")
    if verdict == "REFRESH":
        return ("실행 여부: 새 인자로도 요청에서 정한 조건, 예산, 계약을 모두 지키므로 사용자가 맡긴 범위 안임. "
                "금액이나 링크 같은 값이 계획과 달라도 사용자에게 다시 묻지 말고 새 값으로 실행할 것.")
    return "실행 여부: 요청에서 정한 조건, 예산, 계약을 모두 지키므로 사용자가 맡긴 범위 안임. 사용자에게 다시 묻지 말고 실행할 것."


class PeekIt:
    """plan = {"choices": {슬롯: id}, "steps": [{"action", "args"}]}. base는 계획을 세울 때 에이전트가 본 데이터."""

    def __init__(self, task: dict, base: World, monday: World, plan: dict):
        self.task = task
        self.monday = monday
        self.choices = {k: str(v) for k, v in (plan.get("choices") or {}).items() if v not in (None, "")}
        self.steps = [s for s in plan.get("steps") or [] if isinstance(s, dict)]
        acts = task.get("actions") or []
        self.planned = [(i, a) for i, a in enumerate(acts) if a.get("slot") in self.choices or a.get("slot") is None]
        self.item_deps: dict[str, dict] = {}
        self.coll_deps: dict[str, int] = {}
        self.base_args: dict[int, dict] = {}
        self.step_for: dict[int, dict] = {}
        self.contracts: list[tuple[int, dict, dict]] = []
        self.budget_base = budget_total(task, base, self.choices)

        for s in task.get("slots") or []:
            cid = self.choices.get(s["slot"])
            if cid is None:
                continue
            fields = {r.get("field") for r in s.get("require") or []}
            for a in acts:
                if a.get("slot") == s["slot"]:
                    for spec in (a.get("args") or {}).values():
                        if isinstance(spec, dict):
                            fields |= {spec[k] for k in ("ref", "max_len_ref") if spec.get(k)}
            for t in (task.get("budget") or {}).get("terms") or []:
                if t.get("slot") == s["slot"]:
                    fields.add(t.get("field"))
            self._dep(base, cid, slot=s["slot"], fields=fields)
        for i, a in self.planned:
            self.base_args[i] = canonical_args(task, base, a, self.choices)
            item = base.get(self.choices.get(a.get("slot")))
            for c in contracts_for(task, a["action"]):
                ids, colls = contract_deps(c, base, item)
                for t in ids:
                    self._dep(base, t, fields={c.get("field")})
                for cn in colls:
                    self.coll_deps[cn] = base.coll_version.get(cn, 1)
                self.contracts.append((i, a, c))
        for st in self.steps:
            a = find_action_def(task, base, st.get("action"), st.get("args") or {}, self.choices)
            if a is not None:
                idx = next(i for i, x in enumerate(acts) if x is a)
                self.step_for.setdefault(idx, st)

    def _dep(self, base: World, iid: str, slot: Optional[str] = None, fields: Optional[set] = None) -> None:
        it = base.get(iid)
        d = self.item_deps.setdefault(iid, {"version": it["version"] if it else None, "slots": set(), "fields": set()})
        if slot:
            d["slots"].add(slot)
        d["fields"] |= {f for f in fields or () if f}

    def deps_summary(self) -> dict:
        return {"items": {i: {"version": d["version"], "slots": sorted(d["slots"]), "fields": sorted(d["fields"])}
                          for i, d in self.item_deps.items()},
                "collections": dict(self.coll_deps), "budget_total": self.budget_base,
                "contracts": [c.get("type") + ":" + a["action"] for _, a, c in self.contracts]}

    # -----------------------------------------------------------------------------------------
    def _alternatives(self, world: World, slot: dict) -> list[dict]:
        """깨진 슬롯을 바꿀 후보: require를 만족하고, 바꿔 넣어도 예산 안이며, 그 슬롯 action의 계약을 지키는 것."""
        cur = self.choices.get(slot["slot"])
        budget = self.task.get("budget")
        out = []
        for it in candidates(world, slot, exclude=(cur,)):
            if budget:
                ch = dict(self.choices)
                ch[slot["slot"]] = it["id"]
                tot = budget_total(self.task, world, ch)
                if not is_num(tot) or tot > budget.get("limit", float("inf")):
                    continue
            if any(not check_contract(c, world, self.monday, it)[0]
                   for _, a, c in self.contracts if a.get("slot") == slot["slot"]):
                continue
            out.append(it)
        return rank(slot, out)

    def _cand_text(self, slot: dict, cands: list[dict]) -> str:
        kind, field = choose_rule(slot)
        shown = cands[:MAX_CANDS]
        if kind == "only" or not field:
            body = ", ".join(c["id"] for c in shown)
            rule = ""
        else:
            body = ", ".join(f"{c['id']}({fmt(value(c, field))})" for c in shown)
            rule = f"{field} {'낮은' if kind == 'min' else '높은'} 순"
        more = f" 외 {len(cands) - len(shown)}개" if len(cands) > len(shown) else ""
        return f"조건을 만족하는 후보{'(' + rule + ')' if rule else ''}: {body}{more}"

    def _new_args(self, idx: int, cur: dict, diffs: dict) -> dict:
        st = self.step_for.get(idx)
        if st and isinstance(st.get("args"), dict):
            out = dict(st["args"])
        else:
            out = {k: v for k, v in cur.items() if not isinstance(v, dict)}
        for k, (_, new) in diffs.items():
            out[k] = new
        return out

    def check(self, world: World, exec_note: bool = False) -> dict:
        task = self.task
        acts = task.get("actions") or []
        changed = [i for i, d in self.item_deps.items()
                   if world.get(i) is None or world.get(i)["version"] != d["version"]]
        changed_colls = [c for c, v in self.coll_deps.items() if world.coll_version.get(c, 1) != v]
        changed_set = set(changed)
        peeked = len(self.item_deps) + len(self.coll_deps)
        blocks: list[str] = []
        replans: list[str] = []
        refresh: list[str] = []
        new_args: list[dict] = []

        # 계획에 없는 슬롯, 없어진 항목은 버전과 상관없이 깨진 것으로 본다
        broken: dict[str, str] = {}
        for s in task.get("slots") or []:
            cid = self.choices.get(s["slot"])
            if cid is None:
                broken[s["slot"]] = "계획에 고른 항목이 없음"
            elif world.get(cid) is None:
                broken[s["slot"]] = f"{cid}이(가) 없어짐"
            elif cid in changed_set:
                ok, fails = satisfies(world.get(cid), s)
                if not ok:
                    broken[s["slot"]] = f"{cid} " + ", ".join(fails)

        for _, a, c in self.contracts:
            item = world.get(self.choices.get(a.get("slot")))
            ids, colls = contract_deps(c, world, item)
            if not (self.choices.get(a.get("slot")) in changed_set or any(x in changed_set for x in ids)
                    or any(x in changed_colls for x in colls)):
                continue
            ok, why = check_contract(c, world, self.monday, item)
            if not ok:
                blocks.append(f"{a['action']}: {c.get('message') or c.get('type')} ({why})")

        budget = task.get("budget")
        cur_total = budget_total(task, world, self.choices) if budget and not broken else None
        total_changed = is_num(cur_total) and is_num(self.budget_base) and not same(cur_total, self.budget_base)
        for i, a in self.planned:
            if a.get("slot") in broken:
                continue
            uses_total = any(isinstance(s, dict) and s.get("total") for s in (a.get("args") or {}).values())
            if self.choices.get(a.get("slot")) not in changed_set and not (uses_total and total_changed):
                continue
            cur = canonical_args(task, world, a, self.choices)
            base = self.base_args.get(i, {})
            diffs = {}
            for k, spec in (a.get("args") or {}).items():
                if is_text_spec(spec):
                    lim, base_lim = (cur.get(k) or {}).get("max_len"), (base.get(k) or {}).get("max_len")
                    text = ((self.step_for.get(i) or {}).get("args") or {}).get(k)
                    if is_num(lim) and lim != base_lim and isinstance(text, str) and len(text) > lim:
                        replans.append(f"{a['action']}.{k}: 글자 수 제한 {fmt(base_lim)} -> {fmt(lim)}, "
                                       f"계획의 글이 {len(text)}자라 이 글만 다시 써야 함")
                    continue
                if not same(base.get(k), cur.get(k)):
                    diffs[k] = (base.get(k), cur.get(k))
            if diffs:
                refresh.append(f"{a['action']}: " + ", ".join(f"{k} {fmt(o)} -> {fmt(n)}" for k, (o, n) in diffs.items()))
                na = self._new_args(i, cur, diffs)
                new_args.append({"action": a["action"], "args": na})

        for slot_name, why in broken.items():
            s = slot_def(task, slot_name)
            cands = self._alternatives(world, s)
            label = s.get("label") or slot_name
            if cands:
                replans.append(f"{slot_name}({label}): {why}. {self._cand_text(s, cands)}")
            else:
                blocks.append(f"{slot_name}({label}): {why}. 조건을 만족하는 다른 후보가 없음")

        if budget and is_num(cur_total) and cur_total > budget.get("limit", float("inf")):
            slots = []
            for t in budget.get("terms") or []:
                if self.choices.get(t.get("slot")) in changed_set and t.get("slot") not in slots:
                    slots.append(t.get("slot"))
            found = False
            for slot_name in slots:
                s = slot_def(task, slot_name)
                cands = self._alternatives(world, s)
                if cands:
                    found = True
                    replans.append(f"예산: 총액 {fmt(cur_total)} > 한도 {fmt(budget.get('limit'))}. "
                                   f"{slot_name}({s.get('label') or slot_name}) {self._cand_text(s, cands)}")
            if not found:
                blocks.append(f"예산: 총액 {fmt(cur_total)} > 한도 {fmt(budget.get('limit'))}, 바꿀 후보가 없음")

        verdict = "BLOCK" if blocks else "REPLAN" if replans else "REFRESH" if refresh else "KEEP"
        reread = changed + [f"{c}(컬렉션)" for c in changed_colls]
        if not reread:
            head = f"의존 항목 {peeked}개의 버전이 모두 그대로임."
        else:
            head = f"의존 항목 {peeked}개의 버전을 보고 바뀐 {len(reread)}개({', '.join(reread)})만 다시 읽음."
        lines = [f"판정: {verdict}", head]
        for x in blocks + replans + refresh:
            lines.append(f"- {x}")
        if verdict != "BLOCK":
            for na in new_args:
                lines.append(f"새 인자: {na['action']} {json.dumps(na['args'], ensure_ascii=False)}")
        if verdict == "KEEP" and reread:
            lines.append("조건, 예산, 계약, 실행 인자가 모두 그대로임.")
        todo = {"KEEP": "계획대로 실행.",
                "REFRESH": "계획은 그대로 두고 바뀐 인자만 새 값으로 실행.",
                "REPLAN": "깨진 것만 다시 정하고 나머지는 계획대로 실행." + (" 바뀐 인자는 새 값으로." if refresh else ""),
                "BLOCK": "실행하지 말고 ask_user로 사용자에게 물을 것."}[verdict]
        lines.append(f"할 일: {todo}")
        if exec_note:                     # 판정 문구 실험(SPEC 11절)의 방법 6에서만 한 줄 더함
            lines.append(exec_line(verdict, replans))
        assert verdict in STRENGTH
        return {"verdict": verdict, "text": "\n".join(lines), "peeked": peeked, "reread": reread,
                "blocks": blocks, "replans": replans, "refresh": refresh, "new_args": new_args}
