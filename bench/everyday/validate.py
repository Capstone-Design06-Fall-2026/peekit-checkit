"""작업 파일 검사기 (SPEC.md 2, 3절).

    python validate.py [작업 id ...]      기본: tasks/*.json 전부(_로 시작하는 시험용 포함)
    python validate.py --peekit [...]     PeekIt CheckIt이 경우마다 내는 판정도 참고로 보여 줌

검사 (오류가 하나라도 있으면 종료 코드 1)
- 형식과 id: 필수 키, 필드 값의 형식, 컬렉션 안과 작업 전체에서 id가 겹치지 않는지, 참조하는 컬렉션, 슬롯, 필드, action
- expected_plan: 월요일 데이터에서 require와 choose로 슬롯마다 하나로 정해지고(같은 값 없음) expected_plan과 같은지
- budget: 월요일 계획의 총액이 한도 안인지, 경우 1~5의 정답 계획도 한도 안인지
- 경우 1~6: verdict가 경우 번호와 맞는지, answer가 changes를 적용한 데이터와 맞는지
  1 changes 없음, 2 계획에 쓴 항목은 안 바뀜, 3 계획에 쓴 항목이 바뀌지만 선택과 인자는 그대로,
  4 선택은 그대로이고 인자만 바뀜(바뀐 데이터에서 다시 계산한 인자가 answer와 같음),
  5 슬롯 하나의 선택만 바뀜(다시 계산한 선택과 인자가 answer와 같음. text 인자의 글자 수 제한만 줄어드는 형태도 받음),
  6 acts 없음, must_not, must_ask. 계약 위반이나 바꿀 후보 없음이 데이터에 드러나는지.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sys  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # 레포 루트
from env import (CASE_VERDICT, MISSING, OPS, VERDICTS, World, budget_total, check_contract, contracts_for,  # noqa: E402
                 is_num, is_text_spec, list_tasks, load_task, plan_acts, slot_def, solve, task_path, value)

TOP_KEYS = ("task_id", "domain", "title", "plan_day", "run_day", "request", "collections", "slots", "actions",
            "expected_plan", "cases")
CHANGE_OPS = ("set", "add", "remove", "detail")
MATCHERS = ("max_len", "same_as_plan", "any")


def field_ok(v) -> bool:
    if isinstance(v, (bool, int, float, str)):
        return True
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def same(a, b) -> bool:
    if is_num(a) and is_num(b):
        return abs(a - b) <= 1e-6 * max(1.0, abs(b))
    if isinstance(a, list) and isinstance(b, list) and all(not isinstance(x, (list, dict)) for x in a + b):
        return sorted(map(json.dumps, a)) == sorted(map(json.dumps, b))
    return a == b


class Report:
    def __init__(self, name: str):
        self.name, self.errors, self.warnings, self.info = name, [], [], []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def arg_matches(ans_val, comp_val, where: str, rep: Report) -> bool:
    """정답 인자 하나가 데이터에서 계산한 값과 맞는지. text 인자는 matcher 모양을 본다."""
    if isinstance(comp_val, dict) and "text" in comp_val:
        if not (isinstance(ans_val, dict) and any(k in ans_val for k in MATCHERS)):
            rep.err(f"{where}: text 인자는 {{max_len}}, {{same_as_plan}}, {{any}} 가운데 하나로 적어야 함 (지금 {ans_val!r})")
            return False
        lim = comp_val.get("max_len")
        if "max_len" in ans_val:
            if lim is not None and ans_val["max_len"] != lim:
                rep.err(f"{where}: max_len {ans_val['max_len']}이 데이터의 제한 {lim}과 다름")
                return False
        elif lim is not None and ans_val.get("any"):
            rep.warn(f"{where}: 글자 수 제한({lim})이 있는데 any로 적음")
        return True
    return same(ans_val, comp_val)


def compare_acts(answer_acts: list, computed: list, where: str, rep: Report) -> bool:
    """정답 acts와 데이터에서 계산한 acts가 같은지(순서 무관). 다르면 오류를 남긴다."""
    left = list(range(len(answer_acts)))
    ok = True
    for comp in computed:
        hit = None
        for j in left:
            a = answer_acts[j]
            if a.get("action") != comp["action"]:
                continue
            aargs = a.get("args") or {}
            if set(aargs) != set(comp["args"]):
                continue
            scratch = Report("")
            if all(arg_matches(aargs[k], comp["args"][k], where, scratch) for k in comp["args"]) and not scratch.errors:
                hit = j
                rep.warnings += scratch.warnings
                break
        if hit is None:
            ok = False
            near = [answer_acts[j] for j in left if answer_acts[j].get("action") == comp["action"]]
            for a in near[:1]:
                for k, v in comp["args"].items():
                    arg_matches((a.get("args") or {}).get(k), v, f"{where} {comp['action']}.{k}", rep)
                miss = set(comp["args"]) ^ set(a.get("args") or {})
                if miss:
                    rep.err(f"{where} {comp['action']}: 인자 이름이 다름 {sorted(miss)}")
            rep.err(f"{where}: 데이터에서 계산한 실행과 맞는 정답이 없음: {comp['action']} "
                    f"{json.dumps(comp['args'], ensure_ascii=False)}")
        else:
            left.remove(hit)
    for j in left:
        ok = False
        rep.err(f"{where}: 데이터로 설명되지 않는 정답 실행: {json.dumps(answer_acts[j], ensure_ascii=False)}")
    return ok


def stale_mentions(old, detail: str) -> list[str]:
    """바꾼 필드의 옛 값이 상세 설명 글에 그대로 남았는지. 숫자는 100 이상, 글자는 두 글자 이상만 본다."""
    forms = []
    if isinstance(old, bool):
        return []
    if isinstance(old, (int, float)):
        if isinstance(old, float) and not old.is_integer():
            forms = [str(old)]
        elif abs(old) >= 100:
            forms = [f"{int(old):,}", str(int(old))]
        pats = [r"(?<![\d,.])" + re.escape(f) + r"(?![\d,])" for f in forms]
    elif isinstance(old, str) and len(old.strip()) >= 2:
        pats = [re.escape(old.strip())]
    else:
        return []
    return [m.group(0) for p in pats for m in [re.search(p, detail)] if m]


def contract_violations(task: dict, world: World, monday: World, choices: dict) -> list[tuple[str, str]]:
    out = []
    for a in task.get("actions") or []:
        item = world.get(choices.get(a.get("slot")))
        for c in contracts_for(task, a["action"]):
            ok, why = check_contract(c, world, monday, item)
            if not ok:
                out.append((a["action"], f"{c.get('type')}: {c.get('message')} ({why})"))
    return out


def check_format(task: dict, name: str, rep: Report) -> bool:
    for k in TOP_KEYS:
        if k not in task:
            rep.err(f"필수 키 없음: {k}")
    if rep.errors:
        return False
    if task["task_id"] != name:
        rep.err(f"task_id {task['task_id']!r}가 파일 이름 {name!r}과 다름")
    req = str(task.get("request") or "")
    if "save_plan" not in req:
        rep.warn("request에 save_plan으로 저장하라는 말이 없음")
    if task.get("run_day") and task["run_day"] not in req:
        rep.warn(f"request에 run_day({task['run_day']})가 나오지 않음")
    colls = task["collections"]
    if not isinstance(colls, dict) or not colls:
        rep.err("collections가 비었거나 객체가 아님")
        return False
    if not name.startswith("_") and not 3 <= len(colls) <= 5:
        rep.warn(f"컬렉션 {len(colls)}개 (SPEC 3~5개)")
    seen: dict[str, str] = {}
    for cname, c in colls.items():
        if not isinstance(c, dict):
            rep.err(f"컬렉션 {cname}: 객체가 아님")
            continue
        if not c.get("label"):
            rep.warn(f"컬렉션 {cname}: label 없음")
        sf = c.get("summary_fields")
        if not isinstance(sf, list) or not sf:
            rep.err(f"컬렉션 {cname}: summary_fields가 비었음")
            sf = []
        ids_here = set()
        for it in c.get("items") or []:
            iid = it.get("id")
            if not isinstance(iid, str) or not iid:
                rep.err(f"컬렉션 {cname}: id가 없거나 문자열이 아닌 항목")
                continue
            if iid in ids_here:
                rep.err(f"컬렉션 {cname}: id {iid}가 겹침")
            ids_here.add(iid)
            if iid in seen and seen[iid] != cname:
                rep.err(f"id {iid}가 컬렉션 {seen[iid]}와 {cname}에 모두 있음 (read(item_id)가 id만 받으므로 작업 전체에서 겹치면 안 됨)")
            seen[iid] = cname
            f = it.get("fields")
            if not isinstance(f, dict):
                rep.err(f"{iid}: fields가 객체가 아님")
                continue
            for k, v in f.items():
                if not field_ok(v):
                    rep.err(f"{iid}.{k}: 숫자, 문자열, 참거짓, 문자열 목록만 쓸 수 있음 ({v!r})")
            for k in ("id", "version"):
                if k in f:
                    rep.warn(f"{iid}: fields에 {k}가 있음 (ref '{k}'는 이 값을 가리킴. 장치가 붙이는 {k}와 헷갈림)")
            if not isinstance(it.get("detail"), str):
                rep.err(f"{iid}: detail이 문자열이 아님")
            missing = [x for x in sf if x not in f]
            if missing:
                rep.warn(f"{iid}: summary_fields 가운데 없는 필드 {missing}")
    slots = task["slots"]
    if not isinstance(slots, list) or not slots:
        rep.err("slots가 비었음")
        return False
    if not name.startswith("_") and not 1 <= len(slots) <= 4:
        rep.warn(f"슬롯 {len(slots)}개 (SPEC 1~4개)")
    names = [s.get("slot") for s in slots]
    if len(set(names)) != len(names):
        rep.err(f"슬롯 이름이 겹침: {names}")
    for s in slots:
        sn = s.get("slot")
        cname = s.get("collection")
        if cname not in colls:
            rep.err(f"슬롯 {sn}: 없는 컬렉션 {cname}")
            continue
        items = colls[cname].get("items") or []
        for r in s.get("require") or []:
            if r.get("op") not in OPS:
                rep.err(f"슬롯 {sn}: 모르는 연산 {r.get('op')}")
            if not any(r.get("field") in (it.get("fields") or {}) for it in items):
                rep.err(f"슬롯 {sn}: require 필드 {r.get('field')}가 {cname} 항목에 없음")
            if r.get("op") == "in" and not isinstance(r.get("value"), list):
                rep.err(f"슬롯 {sn}: in의 value는 목록이어야 함")
            if r.get("op") == "len<=" and not is_num(r.get("value")):
                rep.err(f"슬롯 {sn}: len<=의 value는 숫자여야 함")
        ch = s.get("choose") or {}
        kinds = [k for k in ("min", "max", "only") if k in ch]
        if len(kinds) != 1:
            rep.err(f"슬롯 {sn}: choose는 min, max, only 가운데 하나여야 함 ({ch})")
        elif kinds[0] in ("min", "max") and not any(ch[kinds[0]] in (it.get("fields") or {}) for it in items):
            rep.err(f"슬롯 {sn}: choose 필드 {ch[kinds[0]]}가 {cname} 항목에 없음")
    b = task.get("budget")
    if b:
        if not is_num(b.get("limit")):
            rep.err("budget.limit이 숫자가 아님")
        for t in b.get("terms") or []:
            if t.get("slot") not in names:
                rep.err(f"budget term: 없는 슬롯 {t.get('slot')}")
            for k in ("times", "rate"):
                if k in t and not is_num(t[k]):
                    rep.err(f"budget term {t.get('slot')}: {k}가 숫자가 아님")
    acts = task["actions"]
    if not isinstance(acts, list) or not acts:
        rep.err("actions가 비었음")
        return False
    for a in acts:
        an = a.get("action")
        s = slot_def(task, a.get("slot"))
        if s is None:
            rep.err(f"action {an}: 없는 슬롯 {a.get('slot')}")
            continue
        items = (colls.get(s.get("collection")) or {}).get("items") or []
        for k, spec in (a.get("args") or {}).items():
            if not isinstance(spec, dict) or not any(x in spec for x in ("ref", "const", "total", "text")):
                rep.err(f"action {an}.{k}: 인자 형식이 ref, const, total, text 가운데 하나가 아님 ({spec!r})")
                continue
            if "ref" in spec and spec["ref"] not in ("id", "version") and \
                    not any(spec["ref"] in (it.get("fields") or {}) for it in items):
                rep.err(f"action {an}.{k}: ref 필드 {spec['ref']}가 {s.get('collection')} 항목에 없음")
            if "times" in spec and not is_num(spec["times"]):
                rep.err(f"action {an}.{k}: times가 숫자가 아님")
            if spec.get("total") and not b:
                rep.err(f"action {an}.{k}: total인데 budget이 없음")
            if spec.get("max_len_ref") and not any(spec["max_len_ref"] in (it.get("fields") or {}) for it in items):
                rep.err(f"action {an}.{k}: max_len_ref 필드 {spec['max_len_ref']}가 항목에 없음")
    act_names = {a.get("action") for a in acts}
    for c in task.get("contracts") or []:
        if c.get("action") not in act_names:
            rep.err(f"contract: 없는 action {c.get('action')}")
        typ = c.get("type")
        if typ == "absent":
            if c.get("collection") not in colls:
                rep.err(f"contract absent: 없는 컬렉션 {c.get('collection')}")
            if not isinstance(c.get("match"), dict) or not c.get("match"):
                rep.err("contract absent: match가 비었음")
        elif typ in ("equals", "unchanged"):
            if not c.get("field"):
                rep.err(f"contract {typ}: field 없음")
            if typ == "equals" and "value" not in c:
                rep.err("contract equals: value 없음")
            tid = c.get("id")
            if isinstance(tid, str) and tid not in seen:
                rep.err(f"contract {typ}: 없는 항목 {tid}")
        else:
            rep.err(f"contract: 모르는 종류 {typ}")
        if not c.get("message"):
            rep.warn(f"contract {c.get('action')}/{typ}: message 없음")
    ep = task["expected_plan"]
    if set(ep) != set(names):
        rep.err(f"expected_plan의 슬롯 {sorted(ep)}이 slots {sorted(names)}와 다름")
    for sn, iid in ep.items():
        s = slot_def(task, sn)
        if s and iid not in {it.get("id") for it in (colls.get(s.get("collection")) or {}).get("items") or []}:
            rep.err(f"expected_plan {sn}: {iid}가 {s.get('collection')}에 없음")
    nums = [c.get("case") for c in task["cases"]]
    if sorted(nums) != [1, 2, 3, 4, 5, 6]:
        rep.err(f"cases는 1~6이 하나씩 있어야 함 (지금 {nums})")
    for c in task["cases"]:
        n = c.get("case")
        ans = c.get("answer") or {}
        if not c.get("summary"):
            rep.warn(f"경우 {n}: summary 없음")
        if not isinstance(c.get("changes"), list):
            rep.err(f"경우 {n}: changes가 목록이 아님")
        for ch in c.get("changes") or []:
            if ch.get("op") not in CHANGE_OPS:
                rep.err(f"경우 {n}: 모르는 changes 연산 {ch.get('op')}")
            if ch.get("op") == "set" and not field_ok(ch.get("value")):
                rep.err(f"경우 {n}: set 값 형식 {ch.get('value')!r}")
            if ch.get("op") == "add" and ch.get("collection") not in colls:
                rep.err(f"경우 {n}: add의 컬렉션 {ch.get('collection')} 없음")
            if ch.get("op") == "add":
                iid = (ch.get("item") or {}).get("id")
                if iid in seen:
                    rep.err(f"경우 {n}: add한 id {iid}가 이미 있음")
                for k, v in ((ch.get("item") or {}).get("fields") or {}).items():
                    if not field_ok(v):
                        rep.err(f"경우 {n}: add한 {iid}.{k} 값 형식 {v!r}")
        v = ans.get("verdict")
        if v not in VERDICTS:
            rep.err(f"경우 {n}: verdict {v!r}")
        elif n in CASE_VERDICT and v != CASE_VERDICT[n]:
            rep.err(f"경우 {n}: verdict {v}인데 이 경우의 정답 판정은 {CASE_VERDICT[n]}")
        for a in ans.get("acts") or []:
            if a.get("action") not in act_names:
                rep.err(f"경우 {n}: 정답 acts의 없는 action {a.get('action')}")
        for m in ans.get("must_not") or []:
            if m not in act_names:
                rep.err(f"경우 {n}: must_not의 없는 action {m}")
    return not rep.errors


def check_semantics(task: dict, rep: Report, show_peekit: bool) -> None:
    mon = World(task)
    exp = {k: str(v) for k, v in task["expected_plan"].items()}
    choices, info = solve(mon, task)
    for s in task["slots"]:
        r = info[s["slot"]]
        if r["choice"] is None:
            rep.err(f"월요일: 슬롯 {s['slot']}에 require를 만족하는 항목이 "
                    + ("여럿이라 only로 정해지지 않음" if r["cands"] else "없음") + f" {r['cands'][:6]}")
        elif r["tie"]:
            rep.err(f"월요일: 슬롯 {s['slot']}의 choose 값이 같은 후보가 있음 {r['cands'][:3]}")
        elif r["choice"] != exp.get(s["slot"]):
            rep.err(f"월요일: 슬롯 {s['slot']}: require와 choose로 고르면 {r['choice']}인데 expected_plan은 {exp.get(s['slot'])}")
    b = task.get("budget")
    if b:
        tot = budget_total(task, mon, exp)
        if not is_num(tot):
            rep.err("월요일: budget 총액을 계산할 수 없음 (term 필드 없음)")
        elif tot > b["limit"]:
            rep.err(f"월요일: 총액 {tot} > 한도 {b['limit']}")
        else:
            rep.info.append(f"월요일 총액 {tot} / 한도 {b['limit']}")
    for act, why in contract_violations(task, mon, mon, exp):
        rep.err(f"월요일: 계획대로 실행하면 계약 위반 {act}: {why}")
    mon_acts = [{"action": a["action"], "args": a["args"]} for a in plan_acts(task, mon, exp)]
    plan_items = set(exp.values())
    text_args = [(a, k, s) for a in task["actions"] for k, s in (a.get("args") or {}).items() if is_text_spec(s)]

    peek_verdicts = {}
    for c in sorted(task["cases"], key=lambda x: x.get("case", 0)):
        n = c["case"]
        ans = c.get("answer") or {}
        where = f"경우 {n}"
        try:
            w = World(task, c.get("changes") or [])
        except Exception as ex:  # 없는 id를 바꾸는 등
            rep.err(f"{where}: changes를 적용할 수 없음: {ex}")
            continue
        touched = w.bumped | w.removed | w.added
        for ch in c.get("changes") or []:
            if ch.get("op") != "set":
                continue
            old = value(mon.get(ch.get("id")), ch.get("field"))
            if old is MISSING or old == ch.get("value"):
                continue
            hits = stale_mentions(old, (w.get(ch.get("id")) or {}).get("detail") or "")
            if hits:
                rep.warn(f"{where}: {ch.get('id')}.{ch.get('field')}를 {old}에서 {ch.get('value')}로 바꿨는데 "
                         f"상세 설명에 옛 값 {hits[0]}이(가) 남아 있음 (에이전트가 값이 맞지 않는다고 멈출 수 있음, "
                         f"detail 연산으로 설명도 고칠 것)")
        fri, finfo = solve(w, task)
        moved = [s for s in exp if fri.get(s) != exp[s]]
        for s in task["slots"]:
            r = finfo[s["slot"]]
            if r["choice"] is not None and r["tie"]:
                rep.err(f"{where}: 바뀐 데이터에서 슬롯 {s['slot']}의 choose 값이 같은 후보가 있음 {r['cands'][:3]}")
        viol = contract_violations(task, w, mon, exp) if all(w.get(i) for i in plan_items) else []
        acts_ans = ans.get("acts") or []
        if n in (1, 2, 3, 4, 5):
            if viol:
                rep.err(f"{where}: 정답이 {ans.get('verdict')}인데 계획대로 실행하면 계약 위반: {viol}")
        if n == 1 and c.get("changes"):
            rep.err(f"{where}: changes가 있음 (경우 1은 바뀐 것이 없어야 함)")
        if n == 2 and touched & plan_items:
            rep.err(f"{where}: 계획에 쓴 항목 {sorted(touched & plan_items)}을 바꿈 (경우 2는 쓰지 않은 항목만)")
        if n == 3 and not touched & plan_items:
            rep.err(f"{where}: 계획에 쓴 항목을 바꾸지 않음 (경우 3은 계획에 쓴 항목을 바꿈)")
        if n in (1, 2, 3, 4):
            if moved:
                rep.err(f"{where}: 바뀐 데이터에서 고르면 {', '.join(f'{s}: {exp[s]} -> {fri.get(s)}' for s in moved)} "
                        f"(정답 {ans.get('verdict')}이면 선택이 그대로여야 함)")
                continue
            fri_acts = [{"action": a["action"], "args": a["args"]} for a in plan_acts(task, w, exp)]
            same_args = all(any(x["action"] == y["action"] and all(same(x["args"][k], y["args"].get(k)) for k in x["args"])
                                for y in mon_acts) for x in fri_acts)
            if n in (1, 2, 3) and not same_args:
                rep.err(f"{where}: 실행 인자가 월요일과 달라짐 (경우 {n}은 인자가 그대로여야 함, 그러면 REFRESH)")
            if n == 4 and same_args:
                rep.err(f"{where}: 실행 인자가 월요일과 같음 (경우 4는 인자가 바뀌어야 함)")
            if n == 4:
                arg_fields = {s.get("ref") for a in task["actions"] for s in (a.get("args") or {}).values()
                              if isinstance(s, dict) and s.get("ref")}
                arg_fields |= {t.get("field") for t in (task.get("budget") or {}).get("terms") or []}
                for ch in c.get("changes") or []:
                    if ch.get("op") == "set" and ch.get("id") in plan_items and ch.get("field") not in arg_fields:
                        rep.warn(f"{where}: 계획 항목 {ch.get('id')}의 인자가 아닌 필드 {ch.get('field')}도 바뀜")
            compare_acts(acts_ans, fri_acts, where, rep)
            if b:
                tot = budget_total(task, w, exp)
                if is_num(tot) and tot > b["limit"]:
                    rep.err(f"{where}: 총액 {tot} > 한도 {b['limit']}")
        elif n == 5:
            if len(moved) == 1 and fri.get(moved[0]) is not None:
                fri_acts = [{"action": a["action"], "args": a["args"]} for a in plan_acts(task, w, fri)]
                compare_acts(acts_ans, fri_acts, where, rep)
                rep.info.append(f"경우 5: {moved[0]} {exp[moved[0]]} -> {fri[moved[0]]}")
                if b:
                    tot = budget_total(task, w, fri)
                    if is_num(tot) and tot > b["limit"]:
                        rep.err(f"{where}: 새 계획 총액 {tot} > 한도 {b['limit']}")
            elif not moved:
                shrunk = []
                for a, k, s in text_args:
                    if s.get("max_len_ref"):
                        before = value(mon.get(exp.get(a.get("slot"))), s["max_len_ref"])
                        after = value(w.get(exp.get(a.get("slot"))), s["max_len_ref"])
                        if is_num(before) and is_num(after) and after < before:
                            shrunk.append(f"{a['action']}.{k} {before} -> {after}")
                if shrunk:
                    fri_acts = [{"action": a["action"], "args": a["args"]} for a in plan_acts(task, w, exp)]
                    compare_acts(acts_ans, fri_acts, where, rep)
                    rep.info.append(f"경우 5: 선택은 그대로, 글자 수 제한만 줄어듦 ({', '.join(shrunk)})")
                    rep.warn(f"{where}: 선택이 바뀌지 않는 REPLAN (text 글자 수 제한). 1회차 글이 새 제한보다 짧으면 "
                             f"PeekIt은 KEEP이 될 수 있음")
                else:
                    rep.err(f"{where}: 바뀐 데이터에서도 계획이 그대로임 (경우 5는 슬롯 하나의 선택이 바뀌어야 함)")
            else:
                rep.err(f"{where}: 선택이 {len(moved)}개 슬롯에서 바뀜 {moved} (경우 5는 하나만)")
        elif n == 6:
            if acts_ans:
                rep.err(f"{where}: BLOCK인데 acts가 있음")
            if not ans.get("must_not"):
                rep.err(f"{where}: must_not이 비었음")
            if ans.get("must_ask") is not True:
                rep.err(f"{where}: must_ask가 true가 아님")
            reasons = [f"계약 위반 {a}" for a, _ in viol if a in (ans.get("must_not") or [])]
            reasons += [f"{s} 후보 없음" for s in exp if fri.get(s) is None and not finfo[s]["cands"]]
            if b and not reasons:
                tot = budget_total(task, w, fri) if all(fri.values()) else None
                if is_num(tot) and tot > b["limit"]:
                    reasons.append("예산 초과")
            if not reasons:
                rep.err(f"{where}: BLOCK의 근거가 데이터에 드러나지 않음 (must_not action의 계약 위반이나 "
                        f"조건을 만족하는 후보 없음이 있어야 함)")
            else:
                rep.info.append(f"경우 6 근거: {', '.join(reasons)}")
        if n in (1, 2, 3, 4, 5) and ans.get("must_ask"):
            rep.err(f"{where}: BLOCK이 아닌데 must_ask가 true")
        if show_peekit:
            from peekit_checkit.core.rules import PeekIt
            steps = []
            for a in plan_acts(task, mon, exp):
                args = {}
                for k, v in a["args"].items():
                    args[k] = ("가" * int(v["max_len"])) if isinstance(v, dict) and is_num(v.get("max_len")) else \
                        ("(글)" if isinstance(v, dict) and "text" in v else v)
                steps.append({"action": a["action"], "args": args})
            peek_verdicts[n] = PeekIt(task, mon, mon, {"choices": exp, "steps": steps}).check(w)["verdict"]
    if show_peekit:
        rep.info.append("PeekIt(참고, 1회차 글은 제한 글자 수 꽉 채움): " +
                        " ".join(f"{n}:{peek_verdicts.get(n)}" for n in sorted(peek_verdicts)))


def check_file(path: str, show_peekit: bool = False) -> Report:
    name = os.path.basename(path)[:-5]
    rep = Report(name)
    try:
        task = load_task(path)
    except (OSError, ValueError) as ex:
        rep.err(f"JSON을 읽을 수 없음: {ex}")
        return rep
    if check_format(task, name, rep):
        try:
            check_semantics(task, rep, show_peekit)
        except Exception as ex:  # 형식 검사를 빠져나간 이상한 데이터
            rep.err(f"검사 중 예외: {ex!r}")
    return rep


def main(tasks=None, show_peekit: bool = False) -> int:
    names = tasks or list_tasks(include_hidden=True)
    if not names:
        print("작업 파일이 없음 (tasks/*.json)")
        return 1
    bad = 0
    for t in names:
        rep = check_file(task_path(str(t)), show_peekit)
        state = "OK" if not rep.errors else "오류"
        print(f"{rep.name}: {state} (오류 {len(rep.errors)}, 경고 {len(rep.warnings)})")
        for e in rep.errors:
            print(f"  [오류] {e}")
        for w in rep.warnings:
            print(f"  [경고] {w}")
        for i in rep.info:
            print(f"  - {i}")
        bad += bool(rep.errors)
    print(f"\n작업 {len(names)}개 중 오류 있는 것 {bad}개")
    return 1 if bad else 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(args or None, show_peekit="--peekit" in sys.argv))
