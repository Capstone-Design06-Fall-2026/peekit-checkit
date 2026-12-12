"""작업 파일 검사기.

    python validate.py [작업 id ...]      기본: tasks/*.json 전부(_로 시작하는 시험용 포함)

작업 파일에는 규칙(조건, 인자 계산, 예산, 계약)이 없다. 그 규칙은 PeekIt의 전처리가 요청, 계획, 데이터에서 만든다.
그래서 이 검사기는 규칙 없이 확인할 수 있는 것만 본다 (오류가 하나라도 있으면 종료 코드 1).
- 형식과 id: 필수 키, 필드 값의 형식, 컬렉션 안과 작업 전체에서 id가 겹치지 않는지, 참조하는 컬렉션, 슬롯, action,
  문서(documents, 선택)의 형식과 이름이 항목 id와 겹치지 않는지
- expected_plan과 decoys: 슬롯의 컬렉션에 있는 항목인지, 미끼 항목이 계획과 겹치지 않는지
- 경우 1~6: verdict가 경우 번호와 맞는지, changes를 적용할 수 있는지, 정답 실행의 인자가 action 인터페이스와 맞는지
  1 changes 없음(2~6은 있음), 2 계획에 쓴 항목은 안 바뀜, 3 계획에 쓴 항목이 바뀌지만 정답 실행은 경우 1과 같음,
  4 계획에 쓴 항목이 바뀌고 같은 action의 인자만 달라짐, 5 정답 실행이 경우 1과 다름, 6 실행 없음, must_not, must_ask
"""
from __future__ import annotations

import json
import os
import re
import sys

from env import CASE_VERDICT, VERDICTS, World, action_args, list_tasks, load_task, task_path

TOP_KEYS = ("task_id", "domain", "title", "plan_day", "run_day", "request", "collections", "slots", "actions",
            "expected_plan", "cases")
CHANGE_OPS = ("set", "add", "remove", "detail", "doc")
MATCHERS = ("max_len", "same_as_plan", "any")


def field_ok(v) -> bool:
    if isinstance(v, (bool, int, float, str)):
        return True
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


class Report:
    def __init__(self, name: str):
        self.name, self.errors, self.warnings, self.info = name, [], [], []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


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


def acts_key(acts: list) -> list[str]:
    return sorted(json.dumps(a, ensure_ascii=False, sort_keys=True) for a in acts)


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
    if "run_date" in task and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(task["run_date"])):
        rep.err(f"run_date {task['run_date']!r}가 YYYY-MM-DD가 아님")
    data = json.dumps({k: v for k, v in task.items() if k != "request"}, ensure_ascii=False)
    if "run_date" not in task and re.search(r"\d{4}-\d{2}-\d{2}", data):
        rep.warn("데이터에 YYYY-MM-DD 날짜가 있는데 run_date(실행하는 날)가 없음: 조건의 $today가 기본 날짜로 풀림")
    colls = task["collections"]
    if not isinstance(colls, dict) or not colls:
        rep.err("collections가 비었거나 객체가 아님")
        return False
    if not name.startswith("_") and not 3 <= len(colls) <= 5:
        rep.warn(f"컬렉션 {len(colls)}개 (3~5개)")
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
                    rep.warn(f"{iid}: fields에 {k}가 있음 (장치가 붙이는 {k}와 헷갈림)")
            if not isinstance(it.get("detail"), str):
                rep.err(f"{iid}: detail이 문자열이 아님")
            missing = [x for x in sf if x not in f]
            if missing:
                rep.warn(f"{iid}: summary_fields 가운데 없는 필드 {missing}")
    docs = task.get("documents") or {}
    if not isinstance(docs, dict):
        rep.err("documents가 객체가 아님")
        docs = {}
    for dname, d in docs.items():
        if not isinstance(d, dict) or not isinstance(d.get("text"), str) or not d["text"].strip():
            rep.err(f"문서 {dname}: text가 비었거나 문자열이 아님")
            continue
        if not d.get("label"):
            rep.warn(f"문서 {dname}: label 없음")
        if dname in seen:
            rep.err(f"문서 이름 {dname}이 컬렉션 {seen[dname]}의 항목 id와 겹침 (read(item_id)가 둘을 함께 받음)")
    slots = task["slots"]
    if not isinstance(slots, list) or not slots:
        rep.err("slots가 비었음")
        return False
    if not name.startswith("_") and not 1 <= len(slots) <= 4:
        rep.warn(f"슬롯 {len(slots)}개 (1~4개)")
    names = [s.get("slot") for s in slots]
    if len(set(names)) != len(names):
        rep.err(f"슬롯 이름이 겹침: {names}")
    slot_coll = {}
    for s in slots:
        if s.get("collection") not in colls:
            rep.err(f"슬롯 {s.get('slot')}: 없는 컬렉션 {s.get('collection')}")
        slot_coll[s.get("slot")] = s.get("collection")
    acts = task["actions"]
    if not isinstance(acts, list) or not acts:
        rep.err("actions가 비었음")
        return False
    for a in acts:
        an = a.get("action")
        if a.get("slot") not in slot_coll:
            rep.err(f"action {an}: 없는 슬롯 {a.get('slot')}")
        args = a.get("args")
        if not isinstance(args, dict) or not all(isinstance(v, str) for v in args.values()):
            rep.err(f"action {an}: args는 {{인자 이름: 설명 글}}이어야 함")
    act_names = {a.get("action") for a in acts}
    ep = task["expected_plan"]
    if set(ep) != set(names):
        rep.err(f"expected_plan의 슬롯 {sorted(ep)}이 slots {sorted(names)}와 다름")
    for sn, iid in ep.items():
        cname = slot_coll.get(sn)
        if cname in colls and iid not in {it.get("id") for it in colls[cname].get("items") or []}:
            rep.err(f"expected_plan {sn}: {iid}가 {cname}에 없음")
    plan_ids = {str(v) for v in ep.values()}
    for cname, ids in (task.get("decoys") or {}).items():
        if cname not in colls:
            rep.err(f"decoys: 없는 컬렉션 {cname}")
            continue
        have = {it.get("id") for it in colls[cname].get("items") or []}
        for iid in ids:
            if iid not in have:
                rep.err(f"decoys {cname}: 없는 항목 {iid}")
            if iid in plan_ids:
                rep.err(f"decoys {cname}: {iid}가 expected_plan에 있음")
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
            if ch.get("op") == "doc" and (ch.get("doc") not in docs or not isinstance(ch.get("old"), str)
                                          or not ch.get("old") or not isinstance(ch.get("new"), str)):
                rep.err(f"경우 {n}: doc 연산은 있는 문서 이름(doc)과 바꿀 글(old, new)이 필요함")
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
                continue
            need, got = set(action_args(task, a["action"])), set(a.get("args") or {})
            if need != got:
                rep.err(f"경우 {n}: 정답 {a['action']}의 인자 {sorted(got)}가 인터페이스 {sorted(need)}와 다름")
            for k, val in (a.get("args") or {}).items():
                if isinstance(val, dict) and not any(m in val for m in MATCHERS):
                    rep.err(f"경우 {n}: {a['action']}.{k}는 값이거나 {{max_len}}, {{same_as_plan}}, {{any}}여야 함")
        for m in ans.get("must_not") or []:
            if m not in act_names:
                rep.err(f"경우 {n}: must_not의 없는 action {m}")
    return not rep.errors


def check_cases(task: dict, rep: Report) -> None:
    mon = World(task)
    plan_ids = {str(v) for v in task["expected_plan"].values()}
    cases = {c["case"]: c for c in task["cases"]}
    base_acts = acts_key((cases[1].get("answer") or {}).get("acts") or [])
    for n, c in sorted(cases.items()):
        ans = c.get("answer") or {}
        where = f"경우 {n}"
        try:
            w = World(task, c.get("changes") or [])
        except Exception as ex:  # 없는 id를 바꾸는 등
            rep.err(f"{where}: changes를 적용할 수 없음: {ex}")
            continue
        for ch in c.get("changes") or []:
            if ch.get("op") != "set":
                continue
            old = (mon.get(ch.get("id")) or {}).get("fields", {}).get(ch.get("field"))
            if old is None or old == ch.get("value"):
                continue
            hits = stale_mentions(old, (w.get(ch.get("id")) or {}).get("detail") or "")
            if hits:
                rep.warn(f"{where}: {ch.get('id')}.{ch.get('field')}를 {old}에서 {ch.get('value')}로 바꿨는데 "
                         f"상세 설명에 옛 값 {hits[0]}이(가) 남아 있음 (detail 연산으로 설명도 고칠 것)")
        touched = (w.bumped | w.removed) & plan_ids
        acts = ans.get("acts") or []
        if n == 1 and c.get("changes"):
            rep.err(f"{where}: changes가 있음 (경우 1은 바뀐 것이 없어야 함)")
        if n > 1 and not c.get("changes"):
            rep.err(f"{where}: changes가 없음 (경우 2~6은 무언가 바뀌어야 함)")
        if n == 2 and touched:
            rep.err(f"{where}: 계획에 쓴 항목 {sorted(touched)}을 바꿈 (경우 2는 쓰지 않은 항목만)")
        if n in (3, 4) and not touched:
            rep.err(f"{where}: 계획에 쓴 항목을 바꾸지 않음")
        if n in (1, 2, 3) and acts_key(acts) != base_acts:
            rep.err(f"{where}: 정답 실행이 경우 1과 다름 ({ans.get('verdict')}이면 같아야 함)")
        if n == 4:
            if acts_key(acts) == base_acts:
                rep.err(f"{where}: 정답 실행이 경우 1과 같음 (REFRESH면 인자가 바뀌어야 함)")
            if sorted(a.get("action") for a in acts) != sorted(json.loads(k)["action"] for k in base_acts):
                rep.err(f"{where}: 정답 실행의 action이 경우 1과 다름 (REFRESH는 인자만 바뀜)")
        if n == 5 and acts_key(acts) == base_acts:
            rep.err(f"{where}: 정답 실행이 경우 1과 같음 (REPLAN이면 무언가 다시 정해야 함)")
        if n == 6:
            if acts:
                rep.err(f"{where}: BLOCK인데 acts가 있음")
            if not ans.get("must_not"):
                rep.err(f"{where}: must_not이 비었음")
            if ans.get("must_ask") is not True:
                rep.err(f"{where}: must_ask가 true가 아님")
        elif ans.get("must_ask"):
            rep.err(f"{where}: BLOCK이 아닌데 must_ask가 true")


def check_file(path: str) -> Report:
    name = os.path.basename(path)[:-5]
    rep = Report(name)
    try:
        task = load_task(path)
    except (OSError, ValueError) as ex:
        rep.err(f"JSON을 읽을 수 없음: {ex}")
        return rep
    if check_format(task, name, rep):
        try:
            check_cases(task, rep)
        except Exception as ex:  # 형식 검사를 빠져나간 이상한 데이터
            rep.err(f"검사 중 예외: {ex!r}")
    return rep


def main(tasks=None) -> int:
    names = tasks or list_tasks(include_hidden=True)
    if not names:
        print("작업 파일이 없음 (tasks/*.json)")
        return 1
    bad = 0
    for t in names:
        rep = check_file(task_path(str(t)))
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
    sys.exit(main([a for a in sys.argv[1:] if not a.startswith("--")] or None))
