"""Change review after the rules: a decision model reads the diff of changed sources and may raise the verdict."""
import json

import pytest

from peekit_checkit.core import engine, review
from peekit_checkit.core.llm import LLMError
from peekit_checkit.core.spec import normalize

from test_engine import PLAN, SPEC, TASK, World, collection_uri, observed, registered, registry


class FakeDecide:
    def __init__(self, duplicate=0.0, premise=0.0, error=None):
        self.p = {"duplicate": duplicate, "premise": premise}
        self.error = error
        self.inputs = []

    def __call__(self, text, questions):
        self.inputs.append(text)
        if self.error:
            raise self.error
        return ([{"type": "predicate", "name": q["name"], "probability": self.p[q["name"]]} for q in questions],
                {"input_tokens": len(text), "output_tokens": 0, "model": review.MODEL})


def reviewer(decide):
    return lambda plan, changes: review.review(TASK["request"], plan, changes, decide)


def check(case, decide, spec=SPEC):
    reg = registered(spec) if spec is SPEC else unchecked(spec)
    return engine.check(reg, registry(World.for_case(TASK, case)), review=reviewer(decide))


def unchecked(spec):
    monday = World(TASK)
    reg, errors, _ = engine.register(normalize(spec), PLAN, registry(monday), observed(monday))
    assert errors == []
    return json.loads(json.dumps(reg))


def test_no_change_costs_no_call():
    decide = FakeDecide(duplicate=1.0, premise=1.0)
    result = check(1, decide)
    assert result["verdict"] == "KEEP" and decide.inputs == [] and "review" not in result


def test_low_probabilities_keep_the_rule_verdict():
    decide = FakeDecide(duplicate=0.1, premise=0.2)
    result = check(4, decide)
    assert result["verdict"] == "REFRESH" and len(decide.inputs) == 1
    assert result["review"]["probabilities"] == {"duplicate": 0.1, "premise": 0.2}
    assert result["new_args"]


def test_premise_raises_keep_to_replan():
    decide = FakeDecide(premise=0.9)
    assert engine.check(registered(), registry(World.for_case(TASK, 3)))["verdict"] == "KEEP"
    result = check(3, decide)
    assert result["verdict"] == "REPLAN" and "변경 검토" in result["replans"][0]
    assert '"rating": 4.2' in decide.inputs[0]


def test_duplicate_raises_to_block_and_drops_new_args():
    result = check(4, FakeDecide(duplicate=0.8))
    assert result["verdict"] == "BLOCK" and result["new_args"] == []
    assert "변경 검토" in result["blocks"][0]


def test_rules_that_block_skip_the_review():
    decide = FakeDecide()
    assert check(6, decide)["verdict"] == "BLOCK" and decide.inputs == []


def test_failed_review_blocks():
    result = check(4, FakeDecide(error=LLMError("HTTP 500")))
    assert result["verdict"] == "BLOCK" and "변경 검토 실패" in result["blocks"][0]


def test_a_read_source_without_rules_is_peeked_and_reviewed():
    # Preprocessing forgot the contract: the rules alone keep the plan though the room was booked.
    spec = dict(SPEC, contracts=[])
    reg = unchecked(spec)
    assert collection_uri("bookings") in reg["base"]["seen"]
    week = registry(World.for_case(TASK, 6))
    assert engine.check(reg, week)["verdict"] == "KEEP"
    decide = FakeDecide(duplicate=0.9)
    result = engine.check(reg, week, review=reviewer(decide))
    assert result["verdict"] == "BLOCK"
    assert collection_uri("bookings") in decide.inputs[0] and "RM-03" in decide.inputs[0]


def test_json_diff_is_one_line_per_record():
    old = {"items": [{"id": "A", "n": 1}, {"id": "B", "n": 2}]}
    new = {"items": [{"id": "Z", "n": 0}, {"id": "A", "n": 1}, {"id": "B", "n": 3}]}
    assert review.diff_lines(old, new) == ['+ /items[] {"id": "Z", "n": 0}',
                                           '- /items[] {"id": "B", "n": 2}', '+ /items[] {"id": "B", "n": 3}']


def test_text_diff_keeps_line_numbers_and_context():
    old, new = "a\nb\nc\nd", "a\nb\nC\nd"
    assert review.diff_lines(old, new) == ["  2: b", "- 3: c", "+ 3: C", "  4: d"]


def test_answers_without_probability_are_errors():
    def bad(text, questions):
        return [{"name": q["name"]} for q in questions], {}
    with pytest.raises(LLMError):
        review.review("요청", PLAN, {"x": ["+ y"]}, bad)
