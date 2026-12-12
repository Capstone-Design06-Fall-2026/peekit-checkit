"""The core pipeline with a fake internal model: preprocessing output in, Peek/Check verdicts out."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from peekit_checkit.core import engine
from peekit_checkit.core.llm import LLMError
from peekit_checkit.core.preprocess import PlanInput, preprocess, prompt
from peekit_checkit.core.sources import SourceRegistry
from peekit_checkit.core.spec import SCHEMA, SpecError, normalize

BENCH = Path(__file__).resolve().parents[1] / "bench" / "everyday"
sys.path.insert(0, str(BENCH))
from env import EverydaySource, World, collection_uri, item_uri, label, load_task  # noqa: E402

TASK = load_task("_smoke")
ROOM = item_uri("RM-03")
PLAN = {"choices": {"room": ROOM},
        "steps": [{"action": "book_room", "args": {"room_id": "RM-03", "hours": 3, "amount": 27000}}]}


def ref(slot="", source="", path=""):
    return f"@{slot}{path}" if slot else f"{source}#{path}" if source else ""


def none_ref():
    return ref()


# What the internal model should write for the study room request (the rules the task file used to hold).
SPEC = {
    "choices": [{
        "slot": "room", "collection": collection_uri("rooms"),
        "item": ROOM,
        "conditions": [{"path": "/fields/capacity", "op": ">=", "value": "4"},
                       {"path": "/fields/whiteboard", "op": "==", "value": "true"},
                       {"path": "/fields/walk_min", "op": "<=", "value": "10"},
                       {"path": "/fields/rating", "op": ">=", "value": "4.0"}],
        "rank": {"order": "min", "path": "/fields/price_per_hour"}}],
    "conditions": [], "watches": [],
    "bindings": [
        {"step": 0, "arg": "room_id", "kind": "value", "ref": ref("room", "", "/id"), "times": 1, "max_len": none_ref()},
        {"step": 0, "arg": "amount", "kind": "value", "ref": ref("room", "", "/fields/price_per_hour"), "times": 3,
         "max_len": none_ref()}],
    "budget": {"limit": 40000, "terms": [{"ref": ref("room", "", "/fields/price_per_hour"), "times": 3}]},
    "contracts": [{"step": 0, "type": "absent", "subject": none_ref(),
                   "collection": collection_uri("bookings"),
                   "match": [{"path": "/fields/room_id", "value": "", "ref": ref("room", "", "/id")}],
                   "value": "", "message": "팀원이 같은 방을 이미 예약해 둠"}],
}


def registry(world: World) -> SourceRegistry:
    return SourceRegistry([EverydaySource(world)])


def observed(world: World):
    src = EverydaySource(world)
    return [src.read(ROOM), src.read(collection_uri("rooms")), src.read(collection_uri("bookings"))]


class FakeLLM:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def structured(self, system, text, schema):
        assert schema is SCHEMA
        self.prompts.append(text)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return json.loads(json.dumps(answer)), {"input_tokens": 100, "output_tokens": 50,
                                                 "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


def registered(spec=SPEC):
    monday = World(TASK)
    reg, errors, warnings = engine.register(normalize(spec), PLAN, registry(monday), observed(monday))
    assert errors == [] and warnings == []
    return json.loads(json.dumps(reg))      # survives storage


@pytest.mark.parametrize("case", [1, 2, 3, 4, 5, 6])
def test_cases_match_answers(case):
    result = engine.check(registered(), registry(World.for_case(TASK, case)))
    want = next(c for c in TASK["cases"] if c["case"] == case)["answer"]
    assert result["verdict"] == want["verdict"], result


def test_peek_reads_only_what_changed():
    keep = engine.check(registered(), registry(World.for_case(TASK, 2)))
    assert keep["peeked"] == 2 and keep["reread"] == []
    assert "버전이 모두 그대로" in engine.describe(keep, label)


def test_refresh_gives_new_arguments():
    result = engine.check(registered(), registry(World.for_case(TASK, 4)))
    assert result["new_args"] == [{"step": 0, "action": "book_room",
                                   "args": {"room_id": "RM-03", "hours": 3, "amount": 28800}}]
    text = engine.describe(result, label)
    assert "RM-03" in text and 'book_room {"room_id": "RM-03", "hours": 3, "amount": 28800}' in text


def test_replan_lists_candidates_in_rank_order():
    result = engine.check(registered(), registry(World.for_case(TASK, 5)))
    assert result["replans"][0].startswith("room: RM-03 whiteboard=false")
    assert "RM-07(10500), RM-08(11000)" in result["replans"][0]


def test_block_names_the_contract():
    result = engine.check(registered(), registry(World.for_case(TASK, 6)))
    assert result["blocks"] == ["book_room: 팀원이 같은 방을 이미 예약해 둠 (bookings에 BK-01 있음)"]
    assert result["new_args"] == []


def test_register_rejects_rules_that_do_not_fit_the_plan():
    wrong = json.loads(json.dumps(SPEC))
    wrong["choices"][0]["conditions"][1]["value"] = "false"
    wrong["bindings"][1]["ref"] = "@room/fields/price"
    monday = World(TASK)
    reg, errors, _ = engine.register(normalize(wrong), PLAN, registry(monday), observed(monday))
    assert any("조건을 만족하지 않음" in e for e in errors)
    assert any("/fields/price" in e for e in errors)
    assert engine.check(reg, registry(monday))["verdict"] == "BLOCK"


class _Timeout(SourceRegistry):
    """A provider failing with an exception no source contract names (gh running past its time limit)."""

    def peek(self, uri):
        raise subprocess.TimeoutExpired(["gh"], 30)


class _Broken(SourceRegistry):
    def read(self, uri):
        raise RuntimeError("boom")


def test_any_exception_while_checking_blocks():
    peek = engine.check(registered(), _Timeout([EverydaySource(World(TASK))]))
    assert peek["verdict"] == "BLOCK" and "확인할 수 없음" in peek["findings"][0]["text"]
    changed = engine.check(registered(), _Broken([EverydaySource(World.for_case(TASK, 4))]))
    assert changed["verdict"] == "BLOCK" and any("boom" in f["text"] for f in changed["findings"])


def test_unreadable_candidate_collection_is_asked_again_then_blocks():
    wrong = json.loads(json.dumps(SPEC))
    wrong["choices"][0]["collection"] = collection_uri("nope")
    monday = World(TASK)
    inp = PlanInput(request=TASK["request"], plan=PLAN, observed=observed(monday))
    fixed = FakeLLM(wrong, SPEC)
    assert preprocess(inp, registry(monday), fixed).ok
    assert "<problems>" in fixed.prompts[1]
    out = preprocess(inp, registry(monday), FakeLLM(wrong, wrong))
    assert not out.ok and out.errors
    assert engine.check(out.registration, registry(monday))["verdict"] == "BLOCK"


def test_absent_contract_path_no_record_has_is_an_error():
    """기록이 있는데 어느 기록에도 없는 match 경로는 고침 단계로 넘길 등록 오류다(그대로 두면 중복을 못 본다)."""
    world = World(TASK, [{"op": "add", "collection": "bookings",
                          "item": {"id": "BK-09", "fields": {"room_id": "RM-01", "by": "다른 팀", "time": "수 10:00-12:00"},
                                   "detail": ""}}])
    wrong = json.loads(json.dumps(SPEC))
    wrong["contracts"][0]["match"][0]["path"] = "/room_id"
    _, errors, _ = engine.register(normalize(wrong), PLAN, registry(world), observed(world))
    assert any("/room_id가 없어" in e and "fields" in e for e in errors)
    _, errors, warnings = engine.register(normalize(SPEC), PLAN, registry(world), observed(world))
    assert errors == [] and warnings == []


def test_absent_contract_path_on_empty_list_blocks_once_a_record_appears():
    """계획 때 빈 목록이라 경로를 확인할 수 없었으면, 기록이 생긴 뒤 그 경로가 어느 기록에도 없을 때 KEEP이 아니라 BLOCK이다."""
    monday = World(TASK)
    assert not monday.items_in("bookings")
    wrong = json.loads(json.dumps(SPEC))
    wrong["contracts"][0]["match"][0]["path"] = "/room_id"
    reg, errors, _ = engine.register(normalize(wrong), PLAN, registry(monday), observed(monday))
    assert errors == []
    assert engine.check(reg, registry(monday))["verdict"] == "KEEP"
    same_room = World(TASK, [{"op": "add", "collection": "bookings",
                              "item": {"id": "BK-01", "fields": {"room_id": "RM-03", "by": "팀원", "time": "화 19:00-22:00"},
                                       "detail": ""}}])
    r = engine.check(reg, registry(same_room))
    assert r["verdict"] == "BLOCK" and any("/room_id가 없어" in f["text"] for f in r["findings"])


def test_contains_reads_a_list_item_or_words_in_text():
    assert engine.compare(["A", "B"], "contains", "B") and not engine.compare(["A"], "contains", "B")
    text = "북한강이 보이는 2층 독채. 12월 19일 토요일 1박 비어 있음."
    assert engine.compare(text, "contains", "12월 19일")
    assert not engine.compare(text, "contains", "12월 20일") and not engine.compare(text, "contains", 19)


def test_one_binding_per_argument():
    double = json.loads(json.dumps(SPEC))
    double["bindings"].append(dict(double["bindings"][1], ref=ref("room", "", "/fields/capacity"), times=1))
    monday = World(TASK)
    _, errors, _ = engine.register(normalize(double), PLAN, registry(monday), observed(monday))
    assert any("같은 인자" in e for e in errors)


def test_missing_value_says_what_is_there():
    wrong = json.loads(json.dumps(SPEC))
    wrong["contracts"][0] = {"step": 0, "type": "unchanged", "subject": ref("", collection_uri("rooms"), "/fields/name"),
                             "collection": "", "match": [], "value": "", "message": "방 이름이 그대로"}
    monday = World(TASK)
    _, errors, _ = engine.register(normalize(wrong), PLAN, registry(monday), observed(monday))
    assert any("원소 8개의 목록" in e for e in errors), errors


def test_rules_that_defeat_each_other_are_rejected():
    monday = World(TASK)

    def problems(change):
        spec = json.loads(json.dumps(SPEC))
        change(spec)
        _, errors, warnings = engine.register(normalize(spec), PLAN, registry(monday), observed(monday))
        return errors, warnings

    status = {"step": 0, "type": "equals", "subject": ref("room", "", "/fields/whiteboard"), "collection": "",
              "match": [], "value": "true", "message": "화이트보드가 있어야 함"}
    errors, _ = problems(lambda s: s["contracts"].append(status))
    assert any("되풀이" in e for e in errors)  # REPLAN would become BLOCK
    errors, _ = problems(lambda s: s["watches"].append({"source": ROOM, "path": "/fields/price_per_hour", "reason": "요금"}))
    assert any("인자로 옮기는 값을 감시" in e for e in errors)  # REFRESH would become REPLAN
    errors, _ = problems(lambda s: s["choices"][0]["conditions"].append(
        {"path": "/fields/price_per_hour", "op": "==", "value": "9000"}))
    assert any("고정함" in e for e in errors)
    errors, _ = problems(lambda s: s["watches"].append({"source": collection_uri("rooms"), "path": "/3", "reason": "후보"}))
    assert any("후보 목록" in e for e in errors)
    errors, warnings = problems(lambda s: s["watches"].append({"source": collection_uri("bookings"), "path": "",
                                                                "reason": "예약 기록"}))
    assert not errors and any("목록 전체" in w for w in warnings)
    assert problems(lambda s: None) == ([], [])


def test_spec_errors():
    bad = json.loads(json.dumps(SPEC))
    bad["choices"][0]["conditions"][0]["value"] = "four"
    with pytest.raises(SpecError):
        normalize(bad)
    for where, value in (("bindings", "@"), ("bindings", "#/fields/x"), ("bindings", ""), ("item", "@room")):
        bad = json.loads(json.dumps(SPEC))
        if where == "item":
            bad["choices"][0]["item"] = value
        else:
            bad["bindings"][1]["ref"] = value
        with pytest.raises(SpecError):
            normalize(bad)


def test_refs_and_places_are_strings():
    spec = normalize(SPEC)
    assert spec["bindings"][1]["ref"] == {"slot": "room", "source": "", "path": "/fields/price_per_hour"}
    assert spec["bindings"][0]["max_len"] is None
    assert spec["choices"][0]["collection"] == {"source": collection_uri("rooms"), "path": ""}
    other = json.loads(json.dumps(SPEC))
    other["bindings"][1]["ref"] = "https://a.example/b?c=1#frag#/fields/price"
    assert normalize(other)["bindings"][1]["ref"] == {"slot": "", "source": "https://a.example/b?c=1#frag",
                                                      "path": "/fields/price"}


def test_preprocess_repairs_once_then_blocks():
    monday = World(TASK)
    wrong = json.loads(json.dumps(SPEC))
    wrong["choices"][0]["conditions"][1]["value"] = "false"
    inp = PlanInput(request=TASK["request"], plan=PLAN, observed=observed(monday))

    fixed = FakeLLM(wrong, SPEC)
    out = preprocess(inp, registry(monday), fixed)
    assert out.ok and out.attempts == 2 and len(out.usage) == 2
    assert "<problems>" in fixed.prompts[1] and "조건을 만족하지 않음" in fixed.prompts[1]

    out = preprocess(inp, registry(monday), FakeLLM(wrong, wrong))
    assert not out.ok
    assert engine.check(out.registration, registry(monday))["verdict"] == "BLOCK"

    out = preprocess(inp, registry(monday), FakeLLM(LLMError("down", {"input_tokens": 1}), LLMError("down")))
    assert not out.ok and out.usage == [{"input_tokens": 1}]
    assert "내부 LLM 호출 실패" in engine.check(out.registration, registry(monday))["blocks"][0]


def test_prompt_shows_request_plan_and_sources():
    monday = World(TASK)
    text = prompt(PlanInput(request=TASK["request"], plan=PLAN, observed=observed(monday)))
    assert TASK["request"] in text and '"step": 0' in text and f'uri="{ROOM}"' in text


def test_schema_has_no_unions_or_optional_fields():
    def walk(node):
        if isinstance(node, dict):
            assert "anyOf" not in node and not isinstance(node.get("type"), list)
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(SCHEMA)


def test_schema_stays_small():
    """The API refused the schema with nested ref objects (19 objects): the compiled grammar was too large."""
    def objects(node):
        if isinstance(node, dict):
            return (node.get("type") == "object") + sum(objects(v) for v in node.values())
        return sum(objects(v) for v in node) if isinstance(node, list) else 0
    assert objects(SCHEMA) <= 11


def test_clock_conditions_are_checked_without_a_change(tmp_path):
    from peekit_checkit.core.sources import LocalFileSource
    (tmp_path / "post.json").write_text(json.dumps({"status": "open", "deadline": "2026-12-10"}), encoding="utf-8")
    reg_ = SourceRegistry(default=LocalFileSource(tmp_path))
    spec = normalize({"choices": [], "watches": [], "bindings": [], "budget": {"limit": 0, "terms": []},
                      "contracts": [], "conditions": [
                          {"source": "post.json", "path": "/deadline", "op": ">=", "value": '"$today"', "reason": "마감 전"}]})
    plan = {"steps": [{"action": "draft", "args": {}}]}
    reg, errors, _ = engine.register(spec, plan, reg_, today="2026-12-04")
    assert errors == []
    assert engine.check(reg, reg_, today="2026-12-05")["verdict"] == "KEEP"
    late = engine.check(reg, reg_, today="2026-12-11")
    assert late["verdict"] == "BLOCK" and "마감 전" in late["blocks"][0]


GUIDE = "# 설치\nuv sync\n\n# 제출 규칙\n- 파일 이름은 학번.pdf\n- 마감은 12월 11일\n\n# 문의\n조교 메일\n"


def line_watch(path, source="guide.md"):
    return normalize({"choices": [], "conditions": [], "bindings": [], "budget": {"limit": 0, "terms": []},
                      "contracts": [], "watches": [{"source": source, "path": path, "reason": "제출 규칙"}]})


def text_registry(tmp_path):
    from peekit_checkit.core.sources import LocalFileSource
    (tmp_path / "guide.md").write_text(GUIDE, encoding="utf-8")
    (tmp_path / "post.json").write_text('{"status": "open"}', encoding="utf-8")
    return SourceRegistry(default=LocalFileSource(tmp_path))


def test_line_range_paths_in_watches():
    assert line_watch("L5")["watches"][0]["path"] == "L5-L5"
    assert line_watch("L5-L6")["watches"][0]["path"] == "L5-L6"
    assert line_watch("L5-6")["watches"][0]["path"] == "L5-L6"
    for bad in ("L0", "L6-L5", "L", "5-6", "L5-L6/x"):
        with pytest.raises(SpecError):
            line_watch(bad)


def test_text_watch_replans_only_when_its_lines_change(tmp_path):
    reg_ = text_registry(tmp_path)
    plan = {"steps": [{"action": "write_report", "args": {}}]}
    reg, errors, _ = engine.register(line_watch("L4-L6"), plan, reg_)
    assert errors == []
    reg = json.loads(json.dumps(reg))
    guide = tmp_path / "guide.md"

    guide.write_text(GUIDE.replace("조교 메일", "조교 메일 (답장 늦음)"), encoding="utf-8")
    keep = engine.check(reg, reg_)
    assert keep["verdict"] == "KEEP" and keep["reread"] == ["guide.md"]

    guide.write_text("# 소개\n과제 안내\n\n" + GUIDE.replace("uv sync", "uv sync --frozen"), encoding="utf-8")
    assert engine.check(reg, reg_)["verdict"] == "KEEP"     # the rule moved down three lines, unchanged

    guide.write_text(GUIDE.replace("12월 11일", "12월 9일"), encoding="utf-8")
    replan = engine.check(reg, reg_)
    assert replan["verdict"] == "REPLAN"
    assert replan["findings"][0]["path"] == "L4-L6" and "4-6번째 줄" in replan["replans"][0]

    guide.write_text(GUIDE.replace("\n\n# 문의", "\n- 표지 필수\n\n# 문의"), encoding="utf-8")
    assert engine.check(reg, reg_)["verdict"] == "KEEP"     # added right after the range, not inside it

    guide.write_text('{"rules": []}', encoding="utf-8")
    assert engine.check(reg, reg_)["verdict"] == "REPLAN"   # no longer text to compare by line

    guide.unlink()
    assert engine.check(reg, reg_)["verdict"] == "BLOCK"


def test_line_ranges_need_text_lines_that_exist(tmp_path):
    reg_ = text_registry(tmp_path)
    plan = {"steps": [{"action": "write_report", "args": {}}]}
    _, errors, _ = engine.register(line_watch("L1-L1", "post.json"), plan, reg_)
    assert errors and "JSON이 아닌 텍스트" in errors[0]
    _, errors, _ = engine.register(line_watch("L9-L10"), plan, reg_)
    assert errors and "9줄" in errors[0]


def test_prompt_numbers_the_lines_of_text_sources(tmp_path):
    reg_ = text_registry(tmp_path)
    text = prompt(PlanInput(request="보고서 작성", plan={"steps": []},
                            observed=[reg_.read("guide.md"), reg_.read("post.json")]))
    assert "5\t- 파일 이름은 학번.pdf" in text and '{"status": "open"}' in text


# A plan whose basis the agent named (peekit_save_plan's sources): a price list and a guide.
EMPTY = {"choices": [], "conditions": [], "watches": [], "bindings": [], "budget": {"limit": 0, "terms": []},
         "contracts": []}
BASIS_PLAN = {"steps": [{"action": "write_note", "args": {"price": 28000}}]}
PRICE = {"step": 0, "arg": "price", "kind": "value", "ref": "prices.json#/0/price", "times": 1, "max_len": ""}


def write_prices(folder, price):
    (folder / "prices.json").write_text(json.dumps([{"name": "A식당", "price": price}], ensure_ascii=False),
                                        encoding="utf-8")


def basis_registry(tmp_path):
    from peekit_checkit.core.sources import LocalFileSource
    write_prices(tmp_path, 28000)
    (tmp_path / "guide.md").write_text(GUIDE, encoding="utf-8")
    return SourceRegistry(default=LocalFileSource(tmp_path))


def basis_input(reg_, *, declared=True, names=("prices.json", "guide.md")):
    return PlanInput(request="3만 원 이하 식당의 가격을 메모에 적어 줘", plan=BASIS_PLAN,
                     observed=[reg_.read(n) for n in names], declared=declared)


def test_declared_source_without_rules_is_watched_whole(tmp_path):
    reg_ = basis_registry(tmp_path)
    llm = FakeLLM(EMPTY, EMPTY)
    out = preprocess(basis_input(reg_), reg_, llm)
    # Asked once more, naming each basis no rule reads; then each is watched whole.
    assert out.ok and out.attempts == 2
    assert "<problems>" in llm.prompts[1] and "prices.json: 계획의 근거로 지정된 소스인데" in llm.prompts[1]
    assert [(w["source"], w["path"]) for w in out.registration["spec"]["watches"]] == [("prices.json", ""),
                                                                                       ("guide.md", "")]
    # PeekIt's own whole watch is announced, without the advice meant for a model that watched a whole list.
    assert out.warnings == [f"{u}: 이 근거를 읽는 규칙이 없어 전체를 감시함. 바뀌면 다시 정함(REPLAN)"
                            for u in ("prices.json", "guide.md")]
    stored = json.loads(json.dumps(out.registration))
    assert engine.check(stored, reg_)["verdict"] == "KEEP"
    (tmp_path / "guide.md").write_text(GUIDE.replace("학번.pdf", "이름.pdf"), encoding="utf-8")
    assert engine.check(stored, reg_)["verdict"] == "REPLAN"
    (tmp_path / "guide.md").write_text(GUIDE, encoding="utf-8")
    write_prices(tmp_path, 45000)
    assert engine.check(stored, reg_)["verdict"] == "REPLAN"
    (tmp_path / "prices.json").unlink()
    assert engine.check(stored, reg_)["verdict"] == "BLOCK"

    # A basis with a rule keeps it; only the other one is watched whole.
    write_prices(tmp_path, 28000)
    bound = dict(EMPTY, bindings=[PRICE])
    out = preprocess(basis_input(reg_), reg_, FakeLLM(bound, bound))
    assert out.ok and [(w["source"], w["path"]) for w in out.registration["spec"]["watches"]] == [("guide.md", "")]
    write_prices(tmp_path, 29000)
    assert engine.check(out.registration, reg_)["verdict"] == "REFRESH"

    # Sources that are only what the agent read (the bench) get no watch they did not ask for.
    out = preprocess(basis_input(reg_, declared=False), reg_, FakeLLM(EMPTY))
    assert out.ok and out.attempts == 1 and out.registration["spec"]["watches"] == [] and out.warnings == []
    # A plan with no basis is complete with no rules.
    out = preprocess(PlanInput(request="메모를 적어 줘", plan=BASIS_PLAN, declared=True), reg_, FakeLLM(EMPTY))
    assert out.ok and out.attempts == 1 and out.registration["spec"]["watches"] == []
    assert engine.check(out.registration, reg_)["verdict"] == "KEEP"


@pytest.mark.parametrize("bad, problem", [
    (dict(EMPTY, bindings=["price from the list"]), "bindings[0]: 객체 형식이어야 함 (지금 글)"),
    (dict(EMPTY, bindings="price"), "bindings: 목록 형식이어야 함 (지금 글)"),
    (dict(EMPTY, budget=[]), "budget: 객체 형식이어야 함 (지금 목록)"),
    (dict(EMPTY, watches=[{"source": "guide.md", "path": 5, "reason": ""}]), "watches[0].path: 글 형식이어야 함"),
    (dict(EMPTY, bindings=[dict(PRICE, step="0", kind="copy")]), "bindings[0].step: 정수 형식이어야 함"),
    (dict(EMPTY, conditions=[{"source": "prices.json", "path": "/0/price", "op": "<=", "value": 30000,
                              "reason": ""}]), "conditions[0].value: 글 형식이어야 함 (지금 정수)"),
    ([EMPTY], "객체가 아닙니다"),
])
def test_malformed_answer_or_provider_bug_never_raises(tmp_path, bad, problem):
    reg_ = basis_registry(tmp_path)
    llm = FakeLLM(bad, bad)
    out = preprocess(basis_input(reg_), reg_, llm)
    assert not out.ok and problem in out.errors[0]
    assert "<problems>" in llm.prompts[1] and problem in llm.prompts[1]
    assert engine.check(out.registration, reg_)["verdict"] == "BLOCK"


def test_provider_or_normalizer_exceptions_block_instead_of_raising(tmp_path, monkeypatch):
    module = sys.modules["peekit_checkit.core.preprocess"]  # the package exports the function by the same name
    reg_ = basis_registry(tmp_path)
    out = preprocess(basis_input(reg_), reg_, FakeLLM(ValueError("Expecting value"), KeyError("text")))
    assert not out.ok and out.errors == ["내부 LLM 호출 실패: KeyError: 'text'"]
    assert engine.check(out.registration, reg_)["verdict"] == "BLOCK"
    bound = dict(EMPTY, bindings=[PRICE])
    out = preprocess(basis_input(reg_), reg_, FakeLLM(TypeError("bad"), bound))
    assert out.ok and out.attempts == 2

    def broken(raw):
        raise KeyError("rank")
    monkeypatch.setattr(module, "normalize", broken)
    llm = FakeLLM(bound, bound)
    out = preprocess(basis_input(reg_), reg_, llm)
    assert not out.ok and out.errors == ["답을 읽을 수 없음: KeyError: 'rank'"] and "<problems>" in llm.prompts[1]


def test_change_to_an_unruled_declared_source_is_never_keep(tmp_path):
    """SC-005: whatever the model leaves out (all, some or no rules), a change to a declared source no rule names
    is never KEEP. Rules here are random watches; the sources are random JSON objects and a numbered text."""
    import random
    from peekit_checkit.core.sources import LocalFileSource
    for seed in range(40):
        rnd = random.Random(seed)
        folder = tmp_path / str(seed)
        folder.mkdir()
        docs = {f"s{i}.json": {f"k{j}": rnd.randint(1, 9) for j in range(4)} for i in range(3)}
        docs["notes.md"] = "\n".join(f"줄 {j} {rnd.randint(1, 9)}" for j in range(6)) + "\n"

        def write(name, doc):
            (folder / name).write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
        for name, doc in docs.items():
            write(name, doc)
        reg_ = SourceRegistry(default=LocalFileSource(folder))
        names = list(docs)
        ruled = rnd.sample(names, rnd.randint(0, len(names)))
        watches = [{"source": n, "path": f"L{rnd.randint(1, 6)}" if n.endswith(".md") else f"/k{rnd.randint(0, 3)}",
                    "reason": "근거"} for n in ruled]
        answer = dict(EMPTY, watches=watches)
        inp = PlanInput(request="메모를 적어 줘", plan={"steps": [{"action": "write", "args": {}}]},
                        observed=[reg_.read(n) for n in names], declared=True)
        out = preprocess(inp, reg_, FakeLLM(answer, answer))
        assert out.ok, (seed, out.errors)
        stored = json.loads(json.dumps(out.registration))
        assert engine.check(stored, reg_)["verdict"] == "KEEP"
        for name in names:
            if name in ruled:
                continue
            doc = docs[name]
            if isinstance(doc, str):
                lines = doc.split("\n")
                k = rnd.randrange(len(lines) - 1)
                changed = "\n".join(lines[:k] + [lines[k] + " 바뀜"] + lines[k + 1:])
            else:
                key = rnd.choice(list(doc))
                changed = {**doc, key: doc[key] + 10}
            write(name, changed)
            assert engine.check(stored, reg_)["verdict"] != "KEEP", (seed, name)
            write(name, doc)
