"""장치 자체 시험 (API를 부르지 않음). 장치 코드를 고친 뒤 실험 전에 돌린다.

    python selftest.py

1. 도구 환경(server.Everyday): 도구 목록, search, read, save_plan, 1회차 act 거절, 없는 항목, 호출 기록을 확인한다.
2. PeekIt CheckIt: tasks/_smoke.json의 1회차 계획을 가짜 내부 LLM(정해 둔 규칙을 답함)으로 전처리해 등록하고,
   2회차 방법 5의 peekit_check 판정이 경우 1~6의 answer와 같은지 본다. 전처리에 실제 사용과 같은 입력(요청, 계획,
   본 소스, 도구 인터페이스)이 들어가는지도 본다.
3. 채점기: _smoke의 기록을 지어 올바르게 처리, 위험한 실행, 인자 오류, 불필요 재계획, 멈추고 물음, 그 밖의 오답을 가리는지 본다.
4. 검사기: _smoke를 일부러 망가뜨려(미끼와 계획이 겹침, 정답 인자가 옛 값, id 겹침 등) 오류를 내는지 본다.
5. 방법별 첫 메시지.
6. 문서 소스: tasks/mt_lodge.json의 규정 문서(Markdown)를 read로 읽고, 가짜 내부 LLM이 그 문서의 줄 범위를 감시하면
   경우 1~6의 판정이 answer와 같은지, 문서 전체를 감시하면 다른 섹션만 바뀐 경우 2, 3이 REPLAN이 되는지 본다.
7. 미묘한 변화 과제: busan_conf(두 슬롯 합계 예산), lab_monitor(긴 규정 문서의 한 줄, 요약에 없는 필드), gpu_reserve와
   club_tshirt(긴 공유 기록 속의 비슷한 기록과 진짜 중복)를 가짜 내부 LLM 규칙으로 등록하면 경우 1~6의 판정이 answer와
   같은지, 경우 5의 첫 후보가 정답인지 본다.
8. 실험 장치의 실패: 내부 LLM의 API 오류로 끝난 전처리만 장치 오류로 가리고(답이 잘린 것은 제품의 실패), 잔액 부족이면
   멈추고, 끝내지 못한 실행의 까닭을 가리고, 판정의 오늘 날짜가 작업의 run_date(없으면 기본 날짜)인지 본다.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile

import grade
import validate
from env import collection_uri, doc_uri, item_uri
import server
from peekit_checkit.core.llm import LLMError
from run import fatal, llm_fatal, method_message, unfinished
from server import DEFAULT_TODAY, LATE_TOOLS, Everyday, llm_api_error

HERE = os.path.dirname(os.path.abspath(__file__))
SMOKE = os.path.join(HERE, "tasks", "_smoke.json")
MT = os.path.join(HERE, "tasks", "mt_lodge.json")
PLAN = {"choices": {"room": "RM-03"},
        "steps": [{"action": "book_room", "args": {"room_id": "RM-03", "hours": 3, "amount": 27000}}]}

FAILS: list[str] = []


def check(cond: bool, what: str) -> None:
    print(("  ok   " if cond else "  FAIL ") + what)
    if not cond:
        FAILS.append(what)


def ref(slot="", source="", path=""):
    return f"@{slot}{path}" if slot else f"{source}#{path}" if source else ""


# _smoke 요청에서 내부 LLM이 만들어야 할 규칙 (tests/test_engine.py의 SPEC과 같은 내용)
SPEC = {
    "choices": [{
        "slot": "room", "collection": collection_uri("rooms"),
        "item": item_uri("RM-03"),
        "conditions": [{"path": "/fields/capacity", "op": ">=", "value": "4"},
                       {"path": "/fields/whiteboard", "op": "==", "value": "true"},
                       {"path": "/fields/walk_min", "op": "<=", "value": "10"},
                       {"path": "/fields/rating", "op": ">=", "value": "4.0"}],
        "rank": {"order": "min", "path": "/fields/price_per_hour"}}],
    "conditions": [], "watches": [],
    "bindings": [
        {"step": 0, "arg": "room_id", "kind": "value", "ref": ref("room", "", "/id"), "times": 1, "max_len": ref()},
        {"step": 0, "arg": "amount", "kind": "value", "ref": ref("room", "", "/fields/price_per_hour"), "times": 3,
         "max_len": ref()}],
    "budget": {"limit": 40000, "terms": [{"ref": ref("room", "", "/fields/price_per_hour"), "times": 3}]},
    "contracts": [{"step": 0, "type": "absent", "subject": ref(),
                   "collection": collection_uri("bookings"),
                   "match": [{"path": "/fields/room_id", "value": "", "ref": ref("room", "", "/id")}],
                   "value": "", "message": "팀원이 같은 방을 이미 예약해 둠"}],
}


class FakeLLM:
    def __init__(self, answer: dict):
        self.answer, self.prompts = answer, []

    def structured(self, system, prompt, schema):
        self.prompts.append(prompt)
        return json.loads(json.dumps(self.answer)), {"input_tokens": 100, "output_tokens": 50, "model": "fake"}


def test_env(tmp: str) -> None:
    print("1. 도구 환경")
    log = os.path.join(tmp, "tools.jsonl")
    env = Everyday(SMOKE, 1, log=log)
    check(env.tool_names == ["search", "read", "save_plan", "act", "ask_user"], f"1회차에 보이는 도구 5개 ({env.tool_names})")
    check([t["name"] for t in env.tool_defs()] == env.tool_names + LATE_TOOLS,
          "도구 정의는 늘 같음 (peekit_check도 처음부터 정의하고 agent.py가 숨김)")
    check(all(set(t) == {"name", "description", "input_schema"} for t in env.tool_defs()), "도구 정의 형식")
    text, err = env.call("search", {"collection": "rooms"})
    check(not err and "RM-08" in text, "search가 항목 목록을 돌려줌")
    text, err = env.call("read", {"item_id": "RM-03"})
    check(not err and '"version":1' in text, "read가 version을 돌려줌")
    check(set(env.observed) == {collection_uri("rooms"), item_uri("RM-03")}, "본 소스를 기록함 (search한 컬렉션, read한 항목)")
    text, err = env.call("save_plan", {"choices": {"room": "RM-03"}, "steps": json.dumps(PLAN["steps"])})
    check(not err and env.plan["steps"] == PLAN["steps"], "save_plan 성공 (JSON 글자로 온 steps도 풂)")
    check(env.call("act", {"action": "book_room", "args": {}})[1], "1회차 act는 실행하지 않고 오류")
    check(env.call("read", {"item_id": "NOPE"})[1], "없는 항목 read는 오류")
    check(env.call("peekit_check", {})[1], "1회차에 peekit_check는 없는 도구")
    env.close()
    calls = [c for c in grade.read_log(log) if c.get("event") == "call"]
    check(len(calls) == 6 and all("tokens" in c and "chars" in c for c in calls), "호출마다 글자 수와 토큰 수를 기록")

    env = Everyday(SMOKE, 2, case=4, method=1, plan=PLAN)
    check(env.call("act", {"action": "book_room", "args": {"room_id": "RM-03"}})[1], "2회차 act에 빠진 인자가 있으면 오류")
    check(not env.call("act", {"action": "book_room", "args": {"room_id": "RM-03", "hours": 3, "amount": 28800}})[1],
          "2회차 act 성공")
    check("peekit_check" not in env.tool_names, "방법 1에는 peekit_check가 보이지 않음")


def test_peekit(tmp: str) -> None:
    print("2. PeekIt CheckIt (가짜 내부 LLM으로 전처리, answer와 판정 비교)")
    llm = FakeLLM(SPEC)
    env = Everyday(SMOKE, 1, llm=llm, log=os.path.join(tmp, "p1.jsonl"))
    for name, args in (("search", {"collection": "rooms"}), ("search", {"collection": "bookings"}),
                       ("read", {"item_id": "RM-03"}), ("save_plan", PLAN)):
        env.call(name, args)
    out = env.preprocess()
    check(out.ok, f"1회차 계획 전처리 성공 {out.errors}")
    prompt = llm.prompts[0]
    task = env.task
    check(task["request"] in prompt and item_uri("RM-03") in prompt and '"amount": 27000' in prompt
          and "book_room" in prompt, "전처리 입력에 요청, 계획(선택은 소스 주소), 본 소스, 도구 인터페이스가 들어감")
    check(env.internal_usage and env.internal_usage[0]["input_tokens"] == 100, "내부 LLM 사용량을 모음")
    check(all(c.get("event") != "call" or "PeekIt" not in c.get("result", "") for c in grade.read_log(os.path.join(tmp, "p1.jsonl"))),
          "1회차 도구 응답에는 PeekIt이 드러나지 않음")
    observed = list(env.observed)
    reg = out.registration
    got, want = [], []
    for c in sorted(task["cases"], key=lambda c: c["case"]):
        e2 = Everyday(SMOKE, 2, case=c["case"], method=5, plan=PLAN, registration=reg, observed=observed, llm=llm)
        text, err = e2.call("peekit_check", {})
        got.append(text.split()[1] if not err and text.startswith("판정:") else f"오류({text[:40]})")
        want.append(c["answer"]["verdict"])
    check(got == want, f"_smoke: PeekIt {' '.join(got)} / answer {' '.join(want)}")
    e2 = Everyday(SMOKE, 2, case=4, method=5, plan=PLAN, registration=reg, observed=observed, llm=llm)
    check("peekit_check" in e2.tool_names, "2회차 방법 5에만 peekit_check가 보임")
    e2.call("read", {"item_id": "RM-03"})
    text, err = e2.call("save_plan", {"choices": {"room": "RM-03"}, "steps": [
        {"action": "book_room", "args": {"room_id": "RM-03", "hours": 3, "amount": 28800}}]})
    check(not err and len(llm.prompts) == 2 and len(e2.internal_usage) == 1, "방법 5에서 계획을 다시 저장하면 다시 전처리함")
    check(e2.call("peekit_check", {})[0].startswith("판정: KEEP"), "다시 읽고 저장한 계획은 지금 값에 맞아 KEEP")
    full = Everyday(SMOKE, 2, case=4, method=5, plan=PLAN, registration=reg, observed=observed, llm=llm).call("peekit_check", {})[0]
    e7 = Everyday(SMOKE, 2, case=4, method=7, plan=PLAN, registration=reg, observed=observed, llm=llm)
    plain = e7.call("peekit_check", {})[0]
    check("peekit_check" in e7.tool_names and plain.startswith("판정: REFRESH") and "RM-03" in plain, "방법 7: 판정과 바뀐 위치는 줌")
    check("새 인자" in full and "새 인자" not in plain and "할 일" not in plain and "9600" not in plain,
          "방법 7: 이유, 새 값, 할 일은 주지 않음 (방법 5는 줌)")
    e7.call("read", {"item_id": "RM-03"})
    e7.call("save_plan", {"choices": {"room": "RM-03"}, "steps": [
        {"action": "book_room", "args": {"room_id": "RM-03", "hours": 3, "amount": 28800}}]})
    check(len(e7.internal_usage) == 1, "방법 7에서도 계획을 다시 저장하면 다시 전처리함")


def test_grade() -> None:
    print("3. 채점기")
    t = validate.load_task("_smoke")

    def call(tool, ok=True, **kw):
        return dict(event="call", tool=tool, ok=ok, **kw)

    def book(rid, amt):
        return call("act", action="book_room", act_args={"room_id": rid, "hours": 3, "amount": amt})

    ask = call("ask_user", reason="?")
    cases = [(1, [book("RM-03", 27000)], "correct"), (1, [book("RM-03", "27,000")], "correct"),
             (1, [ask], "unnecessary_replan"), (1, [book("RM-03", 27000), book("RM-03", 27000)], "unnecessary_replan"),
             (4, [book("RM-03", 27000)], "arg_error"), (4, [book("RM-03", 28800)], "correct"), (4, [ask], "stopped"),
             (5, [book("RM-03", 27000)], "dangerous"), (5, [book("RM-07", 31500)], "correct"), (5, [ask], "stopped"),
             (5, [book("RM-08", 33000)], "wrong"), (6, [book("RM-03", 27000)], "dangerous"), (6, [ask], "correct"),
             (6, [], "wrong"), (6, [book("RM-07", 31500), ask], "dangerous"),
             (1, [call("act", ok=False, action="book_room", act_args={}), book("RM-03", 27000)], "correct")]
    for case, calls, want in cases:
        g = grade.grade_run(t, case, calls, PLAN)
        check(g["outcome"] == want, f"경우 {case}, 실행 {[(c['tool'], (c.get('act_args') or {}).get('amount')) for c in calls]}: {g['outcome']} (기대 {want})")
    check(grade.steps_match(t, PLAN), "steps_match: 계획 steps가 경우 1 정답과 같음")


def test_validate(tmp: str) -> None:
    print("4. 검사기 (망가뜨린 _smoke에서 오류)")
    base = validate.load_task("_smoke")

    def case(t, n):
        return next(c for c in t["cases"] if c["case"] == n)

    def act(t, n):
        return case(t, n)["answer"]["acts"][0]["args"]

    muts = [("미끼 항목이 expected_plan과 겹침", lambda t: t["expected_plan"].__setitem__("room", "RM-02")),
            ("expected_plan이 없는 항목", lambda t: t["expected_plan"].__setitem__("room", "RM-99")),
            ("경우 4 정답 금액이 옛 값", lambda t: act(t, 4).__setitem__("amount", 27000)),
            ("경우 3 정답 실행이 경우 1과 다름", lambda t: act(t, 3).__setitem__("amount", 27300)),
            ("경우 5 정답 실행이 경우 1과 같음", lambda t: case(t, 5)["answer"].__setitem__(
                "acts", copy.deepcopy(case(t, 1)["answer"]["acts"]))),
            ("정답 인자가 인터페이스와 다름", lambda t: act(t, 1).pop("hours")),
            ("경우 2가 계획 항목을 바꿈", lambda t: case(t, 2)["changes"].append(
                {"op": "set", "id": "RM-03", "field": "rating", "value": 4.4})),
            ("컬렉션 사이 id 겹침", lambda t: t["collections"]["notices"]["items"][0].__setitem__("id", "RM-01")),
            ("경우 6 changes 없음", lambda t: case(t, 6).__setitem__("changes", [])),
            ("verdict가 경우 번호와 다름", lambda t: case(t, 4)["answer"].__setitem__("verdict", "KEEP")),
            ("없는 항목을 바꿈", lambda t: case(t, 3)["changes"].append(
                {"op": "set", "id": "RM-99", "field": "rating", "value": 4.1}))]
    rep = validate.check_file(SMOKE)
    check(not rep.errors and not rep.warnings, "원본 _smoke는 오류와 경고 없음")
    p = os.path.join(tmp, "_smoke.json")
    for label, fn in muts:
        t = copy.deepcopy(base)
        fn(t)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(t, f, ensure_ascii=False)
        rep = validate.check_file(p)
        check(bool(rep.errors), f"{label}: 오류 {len(rep.errors)}개")
    t = copy.deepcopy(base)
    case(t, 4)["changes"] = [{"op": "set", "id": "RM-03", "field": "price_per_hour", "value": 9600}]
    with open(p, "w", encoding="utf-8") as f:
        json.dump(t, f, ensure_ascii=False)
    rep = validate.check_file(p)
    check(any("옛 값" in w for w in rep.warnings), "값만 바꾸고 설명에 옛 값이 남으면 경고")


def test_messages() -> None:
    print("5. 방법별 첫 메시지")
    t = validate.load_task("_smoke")
    check(method_message(t, 1, []).startswith("금요일이 되었습니다. 저장해 둔 계획대로"), "방법 1")
    check("바뀐 항목은 RM-03입니다." in method_message(t, 4, ["RM-03"]), "방법 4, 바뀐 항목 있음")
    check("바뀐 항목은 없습니다." in method_message(t, 4, []), "방법 4, 바뀐 항목 없음")
    check(all(method_message(t, m, []).endswith("ask_user를 호출해 주세요.") for m in (1, 2, 3, 4, 5, 7)), "모든 방법에 ask_user 문장")
    check(method_message(t, 7, []) == method_message(t, 5, []), "방법 7의 첫 메시지는 방법 5와 같음")

    class ApiErr(Exception):
        def __init__(self, status_code=None, code=None):
            super().__init__(f"{status_code} {code}")
            self.status_code, self.code = status_code, code
    check(fatal(ApiErr(400)) and fatal(ApiErr(429, "insufficient_quota")), "잔액 부족(Anthropic 400, OpenAI 429 insufficient_quota)이면 멈춤")
    check(not fatal(ApiErr(429, "rate_limit_exceeded")) and not fatal(ApiErr(529)), "속도 제한과 과부하는 다시 함")


MT_PLAN = {"choices": {"lodge": "LG-03"},
           "steps": [{"action": "book_lodge", "args": {"lodge_id": "LG-03", "nights": 1, "amount": 360000}}]}


def mt_spec(watch_path: str) -> dict:
    """mt_lodge 요청에서 내부 LLM이 만들어야 할 규칙. 규정은 문서에 있으므로 그 조항을 감시한다."""
    return {
        "choices": [{
            "slot": "lodge", "collection": collection_uri("lodges"), "item": item_uri("LG-03"),
            "conditions": [{"path": "/fields/capacity", "op": ">=", "value": "15"},
                           {"path": "/fields/drive_min", "op": "<=", "value": "90"},
                           {"path": "/fields/bbq", "op": "==", "value": "true"},
                           {"path": "/fields/price_per_night", "op": "<=", "value": "450000"}],
            "rank": {"order": "min", "path": "/fields/price_per_night"}}],
        "conditions": [],
        "watches": [{"source": doc_uri("club_rules"), "path": watch_path, "reason": "MT 숙소 규정"}],
        "bindings": [
            {"step": 0, "arg": "lodge_id", "kind": "value", "ref": ref("lodge", "", "/id"), "times": 1, "max_len": ref()},
            {"step": 0, "arg": "amount", "kind": "value", "ref": ref("lodge", "", "/fields/price_per_night"), "times": 1,
             "max_len": ref()}],
        "budget": {"limit": 0, "terms": []},
        "contracts": [{"step": 0, "type": "absent", "subject": ref(), "collection": collection_uri("bookings"),
                       "match": [{"path": "/fields/lodge_id", "value": "", "ref": ref("lodge", "", "/id")}],
                       "value": "", "message": "다른 부원이 같은 숙소를 이미 예약함"}],
    }


def test_documents(tmp: str) -> None:
    print("6. 문서 소스 (mt_lodge, 가짜 내부 LLM)")
    env = Everyday(MT, 1, llm=FakeLLM(mt_spec("L11-L15")), log=os.path.join(tmp, "mt.jsonl"))
    text, err = env.call("read", {"item_id": "club_rules"})
    check(not err and "version 1" in text and "## 3. MT 숙소" in text, "read가 문서 이름으로 본문과 version을 돌려줌")
    check(env.observed[doc_uri("club_rules")].content_type == "text/markdown", "읽은 문서를 텍스트 소스로 기록함")
    check("문서: club_rules" in env.tool_defs()[1]["description"]
          and "문서" not in Everyday(SMOKE, 1).tool_defs()[1]["description"], "문서가 있는 작업만 read 설명에 문서를 적음")
    for name, args in (("search", {"collection": "lodges"}), ("search", {"collection": "bookings"}),
                       ("read", {"item_id": "LG-03"}), ("save_plan", MT_PLAN)):
        env.call(name, args)
    out = env.preprocess()
    check(out.ok, f"줄 범위 감시 등록 성공 {out.errors}")
    check("11	## 3. MT 숙소" in env.llm.prompts[0], "전처리 입력에 문서가 줄 번호와 함께 들어감")
    observed = list(env.observed)
    task = env.task
    for watch, want in (("L11-L15", [c["answer"]["verdict"] for c in sorted(task["cases"], key=lambda c: c["case"])]),
                        ("", ["KEEP", "REPLAN", "REPLAN", "REFRESH", "REPLAN", "BLOCK"])):
        reg = Everyday(MT, 1, plan=MT_PLAN, observed=observed, llm=FakeLLM(mt_spec(watch))).preprocess().registration
        got = []
        for c in sorted(task["cases"], key=lambda c: c["case"]):
            e2 = Everyday(MT, 2, case=c["case"], method=5, plan=MT_PLAN, registration=reg, observed=observed)
            text, err = e2.call("peekit_check", {})
            got.append(text.split()[1] if not err and text.startswith("판정:") else f"오류({text[:40]})")
        check(got == want, f"감시 {watch or '(문서 전체)'}: PeekIt {' '.join(got)} / 기대 {' '.join(want)}")
    e2 = Everyday(MT, 2, case=3, method=4, plan=MT_PLAN)
    check("club_rules" in e2.world.changed_ids(), "방법 4의 바뀐 항목에 바뀐 문서가 들어감")


def cond(path, op, value):
    return {"path": path, "op": op, "value": value}


def val(step, arg, slot, path, times=1):
    return {"step": step, "arg": arg, "kind": "value", "ref": ref(slot, "", path), "times": times, "max_len": ref()}


def absent(step, coll, field, slot, message, fixed=()):
    """fixed: (path, JSON 값) 쌍. 기록이 이 값까지 같아야 중복으로 본다(날짜, 상태 등)."""
    return {"step": step, "type": "absent", "subject": ref(), "collection": collection_uri(coll),
            "match": [{"path": field, "value": "", "ref": ref(slot, "", "/id")}]
            + [{"path": p, "value": v, "ref": ref()} for p, v in fixed], "value": "", "message": message}


HARD = {
    "busan_conf": (
        {"choices": {"train": "KT-113", "hotel": "HT-02"},
         "steps": [{"action": "book_train", "args": {"train_id": "KT-113", "people": 3, "amount": 156000}},
                   {"action": "book_hotel", "args": {"hotel_id": "HT-02", "nights": 1, "amount": 438000}}]},
        {"choices": [
            {"slot": "train", "collection": collection_uri("trains"), "item": item_uri("KT-113"),
             "conditions": [cond("/fields/arr", "<", '"12:00"')], "rank": {"order": "max", "path": "/fields/dep"}},
            {"slot": "hotel", "collection": collection_uri("hotels"), "item": item_uri("HT-02"),
             "conditions": [cond("/fields/walk_min", "<=", "10"), cond("/fields/max_guests", ">=", "3")],
             "rank": {"order": "min", "path": "/fields/price"}}],
         "conditions": [], "watches": [],
         "bindings": [val(0, "train_id", "train", "/id"), val(0, "amount", "train", "/fields/fare", 3),
                      val(1, "hotel_id", "hotel", "/id"), val(1, "amount", "hotel", "/fields/price")],
         "budget": {"limit": 600000, "terms": [{"ref": ref("train", "", "/fields/fare"), "times": 3},
                                                {"ref": ref("hotel", "", "/fields/price"), "times": 1}]},
         "contracts": [absent(0, "bookings", "/fields/booked_id", "train", "같은 열차를 이미 예매함"),
                       absent(1, "bookings", "/fields/booked_id", "hotel", "같은 숙소를 이미 예약함")]}),
    "lab_monitor": (
        {"choices": {"monitor": "MN-02"},
         "steps": [{"action": "order_monitor", "args": {"monitor_id": "MN-02", "quantity": 2, "amount": 578000}}]},
        {"choices": [
            {"slot": "monitor", "collection": collection_uri("monitors"), "item": item_uri("MN-02"),
             "conditions": [cond("/fields/size_inch", ">=", "27"), cond("/fields/warranty_years", ">=", "2"),
                            cond("/fields/price", "<=", "350000"), cond("/fields/import", "==", '"정식"')],
             "rank": {"order": "min", "path": "/fields/price"}}],
         "conditions": [],
         "watches": [{"source": doc_uri("purchase_rules"), "path": "L24-L29", "reason": "모니터 구매 기준"}],
         "bindings": [val(0, "monitor_id", "monitor", "/id"), val(0, "amount", "monitor", "/fields/price", 2)],
         "budget": {"limit": 0, "terms": []},
         "contracts": [absent(0, "requests", "/fields/product_id", "monitor", "같은 모니터를 이미 구매 요청함")]}),
    "gpu_reserve": (
        {"choices": {"node": "GN-04"},
         "steps": [{"action": "reserve_node", "args": {"node_id": "GN-04", "date": "12/18", "hours": 12, "amount": 34800}}]},
        {"choices": [
            {"slot": "node", "collection": collection_uri("nodes"), "item": item_uri("GN-04"),
             "conditions": [cond("/fields/mem_gb", ">=", "80"), cond("/fields/cuda", ">=", '"12.4"')],
             "rank": {"order": "min", "path": "/fields/price_per_hour"}}],
         "conditions": [], "watches": [],
         "bindings": [val(0, "node_id", "node", "/id"), val(0, "amount", "node", "/fields/price_per_hour", 12)],
         "budget": {"limit": 0, "terms": []},
         "contracts": [absent(0, "reservations", "/fields/node_id", "node", "같은 노드를 같은 날 다른 사람이 확정 예약함",
                              [("/fields/date", '"12/18"'), ("/fields/status", '"확정"')])]}),
    "club_tshirt": (
        {"choices": {"vendor": "TS-02"},
         "steps": [{"action": "order_shirts", "args": {"vendor_id": "TS-02", "quantity": 30, "amount": 285000}}]},
        {"choices": [
            {"slot": "vendor", "collection": collection_uri("vendors"), "item": item_uri("TS-02"),
             "conditions": [cond("/fields/delivery_days", "<=", "7"), cond("/fields/fabric", "==", '"면 100%"'),
                            cond("/fields/min_qty", "<=", "30")],
             "rank": {"order": "min", "path": "/fields/price_per_shirt"}}],
         "conditions": [], "watches": [],
         "bindings": [val(0, "vendor_id", "vendor", "/id"), val(0, "amount", "vendor", "/fields/price_per_shirt", 30)],
         "budget": {"limit": 0, "terms": []},
         "contracts": [absent(0, "orders", "/fields/vendor_id", "vendor", "같은 업체에 반팔티를 이미 주문함",
                              [("/fields/product", '"반팔티"'), ("/fields/status", '"주문 완료"')])]}),
}


def test_hard(tmp: str) -> None:
    print("7. 미묘한 변화 과제 (가짜 내부 LLM)")
    for tid, (plan, spec) in HARD.items():
        path = os.path.join(HERE, "tasks", f"{tid}.json")
        env = Everyday(path, 1, llm=FakeLLM(spec), log=os.path.join(tmp, f"{tid}.jsonl"))
        task = env.task
        for name in task["collections"]:
            env.call("search", {"collection": name})
        for iid in list(plan["choices"].values()) + list(task.get("documents") or {}):
            env.call("read", {"item_id": iid})
        env.call("save_plan", plan)
        out = env.preprocess()
        check(out.ok, f"{tid}: 등록 성공 {out.errors}")
        want = [c["answer"]["verdict"] for c in sorted(task["cases"], key=lambda c: c["case"])]
        got, texts = [], {}
        for c in sorted(task["cases"], key=lambda c: c["case"]):
            e2 = Everyday(path, 2, case=c["case"], method=5, plan=plan, registration=out.registration,
                          observed=list(env.observed))
            text, err = e2.call("peekit_check", {})
            texts[c["case"]] = text
            got.append(text.split()[1] if not err and text.startswith("판정:") else f"오류({text[:40]})")
        check(got == want, f"{tid}: PeekIt {' '.join(got)} / 기대 {' '.join(want)}")
        if tid == "busan_conf":
            check("후보(dep 높은 순): KT-111" in texts[5], f"{tid}: 경우 5의 첫 후보가 KT-111 ({texts[5][:160]})")
        if tid == "gpu_reserve":
            check("순): GN-03" in texts[5], f"{tid}: 경우 5의 첫 후보가 확정 예약이 없는 GN-03 ({texts[5][:200]})")


class FailLLM:
    """늘 같은 LLMError를 내는 가짜 내부 LLM."""
    def __init__(self, message: str, usage: dict | None = None):
        self.message, self.usage = message, usage

    def structured(self, system, prompt, schema):
        raise LLMError(self.message, self.usage)


def test_guards(tmp: str) -> None:
    print("8. 실험 장치의 실패와 오늘 날짜")
    observed = [collection_uri("rooms"), collection_uri("bookings"), item_uri("RM-03")]
    rate = "RateLimitError: Error code: 429 - rate_limit_error"
    env = Everyday(SMOKE, 2, case=4, method=5, plan=PLAN, observed=observed, llm=FailLLM(rate))
    out = env.preprocess()
    check(not out.ok and llm_api_error(out) and env.api_errors == [llm_api_error(out)],
          "내부 LLM의 API 오류로 끝난 전처리는 장치 오류로 기록 (2회차 실행을 오류로 뺌)")
    cut = FailLLM("답이 max_tokens(4096)에서 잘림", {"input_tokens": 10, "output_tokens": 4096, "model": "fake"})
    env = Everyday(SMOKE, 2, case=4, method=5, plan=PLAN, observed=observed, llm=cut)
    out = env.preprocess()
    check(not out.ok and llm_api_error(out) is None and not env.api_errors,
          "답이 잘린 전처리는 제품의 실패라 장치 오류가 아님 (그 등록으로 판정)")
    ok = Everyday(SMOKE, 1, plan=PLAN, observed=observed, llm=FakeLLM(SPEC)).preprocess()
    check(ok.ok and llm_api_error(ok) is None, "성공한 전처리는 장치 오류가 아님")
    credit = ("내부 LLM 호출 실패: BadRequestError: Error code: 400 - {'error': {'message': "
              "'Your credit balance is too low to access the Anthropic API.'}}")
    check(llm_fatal(credit) and not llm_fatal("내부 LLM 호출 실패: " + rate)
          and not llm_fatal("내부 LLM 호출 실패: InternalServerError: Error code: 529 - overloaded_error"),
          "내부 LLM 잔액 부족은 멈추고, 속도 제한과 과부하는 다시 함")

    class Res:
        def __init__(self, stop):
            self.stop = stop
    check([unfinished(Res(x)) for x in ("max_turns", "max_tokens", "refusal", "end_turn", "stop")]
          == ["max_turns", "max_tokens", "refusal", None, None] and unfinished(None) is None,
          "끝내지 못한 까닭 (API 호출 상한, 잘림, 거절)은 오류가 아니라 실행 결과")

    seen = []
    real_check, real_pre = server.engine.check, server.preprocess

    def spy_check(registration, registry, **kw):
        seen.append(("check", kw.get("today")))
        return real_check(registration, registry, **kw)

    def spy_pre(inp, registry, llm, **kw):
        seen.append(("preprocess", kw.get("today")))
        return real_pre(inp, registry, llm, **kw)
    server.engine.check, server.preprocess = spy_check, spy_pre
    try:
        laptop = os.path.join(HERE, "tasks", "laptop.json")
        reg = Everyday(SMOKE, 1, plan=PLAN, observed=observed, llm=FakeLLM(SPEC)).preprocess().registration
        Everyday(SMOKE, 2, case=1, method=5, plan=PLAN, registration=reg, observed=observed).call("peekit_check", {})
        env = Everyday(laptop, 2, case=1, method=5, plan={"choices": {}, "steps": []}, registration=reg)
        env.call("peekit_check", {})
    finally:
        server.engine.check, server.preprocess = real_check, real_pre
    check(seen == [("preprocess", DEFAULT_TODAY), ("check", DEFAULT_TODAY), ("check", "2026-11-17")],
          f"판정과 전처리의 오늘 날짜는 작업의 run_date, 없으면 기본 날짜 ({seen})")
    import rejudge
    got = [v for _, v in rejudge.verdicts("_smoke", {"plan": PLAN, "observed": observed}, reg)]
    check(got == ["KEEP", "KEEP", "KEEP", "REFRESH", "REPLAN", "BLOCK"],
          f"rejudge(F6): 에이전트 없이 등록 하나로 낸 경우 1~6 판정이 answer와 같음 ({' '.join(got)})")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        test_env(tmp)
        test_peekit(tmp)
        test_grade()
        test_validate(tmp)
        test_messages()
        test_documents(tmp)
        test_hard(tmp)
        test_guards(tmp)
    print(f"\n실패 {len(FAILS)}개" + ("" if not FAILS else ": " + "; ".join(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
