"""Preprocessing: the internal model writes down what a plan relies on, and the engine registers it.

This is the single entry for real use and the benchmark. Both pass the same kind of input: the user's
request, the agent's plan, and the sources the agent read (uri, version, content). Nothing about the rules
is given; the model creates the conditions, argument bindings, budget and contracts, and the engine checks
them against the sources. A rejected answer goes back to the model once with the problems found. If it still
fails, the registration blocks.

When the sources are the ones the agent named as the plan's basis (declared, as peekit_save_plan's are), a basis no
rule reads is pointed out to the model once more, and then watched whole: an answer that leaves out a rule must not
let a change to that basis pass unseen.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from . import engine
from .llm import LLMError
from .sources import SourceRegistry, SourceSnapshot
from .spec import SCHEMA, SpecError, normalize

MAX_SOURCE_CHARS = 20000
MAX_LIST = 20
WHOLE = "근거 전체"
UNRULED = ("{uri}: 계획의 근거로 지정된 소스인데 이 소스를 읽는 규칙이 없음. 계획이 기대는 값이 있으면 그 자리를 "
           "bindings, conditions, watches로 적을 것. 그대로 두면 이 소스 전체를 감시해 어디가 바뀌어도 다시 정하게 됨")
WATCHED = "{uri}: 이 근거를 읽는 규칙이 없어 전체를 감시함. 바뀌면 다시 정함(REPLAN)"

SYSTEM = """You are the preprocessing step of PeekIt CheckIt, a checker that runs before an AI agent executes a plan.

An agent read some sources, made a plan from the user's request, and will execute it later. Before execution PeekIt
peeks the versions of the sources the plan depends on, re-reads only the ones that changed, and decides:
- KEEP: nothing the plan relies on changed in a way that matters.
- REFRESH: an action argument copied from a source changed; run with the new value.
- REPLAN: a chosen item broke a condition but other candidates meet every condition, a watched input changed, or
  written text is now over a lowered length limit.
- BLOCK: a contract of an irreversible action would be broken, or a condition broke and there is no alternative.

Your job is to write down exactly what this plan relies on, as rules over the sources. Fill every section; use an
empty list (or limit 0) when a section does not apply.

choices: one entry per choice the plan made among candidates (every key of plan.choices; when the plan has no
  choices, only if it picked one element out of a list). collection is the place that lists all candidates, item
  is the place of the chosen item. conditions are all the requirements from the request the chosen item must meet,
  as predicates on the item's JSON (path relative to the item). rank is how the plan picked among candidates that
  meet every condition: min or max of a field, or none when only one item can qualify.
conditions: requirements from the request on a single source that is not a choice among candidates (for example a
  posting must still be open). Use the value "\\"$today\\"" for "the date of execution" only when the request ties
  the requirement to the current date and gives no explicit date.
watches: inputs whose any change means the plan must be reconsidered, such as reference material a written text
  is based on. Never watch descriptions that do not affect the plan's choices or arguments. A text source that is
  not JSON (Markdown, code) is shown with line numbers; watch it with path "L12-L30" (or "L12") naming only the
  lines the plan relies on, so changes elsewhere in the file keep the plan. Use "" only when the whole text matters.
bindings: one entry per plan step argument whose value was copied or computed from source data. kind value: ref
  points to the field, times is the constant multiplier (1 when copied as is). kind total: the argument is the
  budget total. kind text: free text the agent writes; max_len is the field that limits its length (empty string
  if none). Leave ref empty for total and text, and max_len empty for value and total. Constants from the request
  need no binding. A value binding means the argument equals the field (times the multiplier); an argument that
  combines several values or embeds a value in other text gets no value binding: watch the fields it uses instead.
budget: when the request sets a spending limit, the limit and the terms that add up to the total (ref x times).
  Otherwise limit 0 and no terms.
contracts: what must hold when an irreversible action runs for it to be safe, so violating it blocks execution.
  absent: no record in a collection matches given fields (a duplicate booking, application or order).
  equals: a field must equal a value (a service notice must still say normal, a pull request must still be open).
  unchanged: a value must not change after planning (a branch head someone else might push to).
  Add a contract only when the request or the nature of the action calls for it. step is the plan step it guards,
  or -1 for the whole plan. When a source records what was already done (bookings, payments, invitations,
  applications, orders), guard an irreversible action with an absent contract against doing the same thing twice.

Keep the sections from defeating each other:
- A requirement on a chosen item belongs only in that choice's conditions. Never repeat it as a contract: a broken
  condition must let PeekIt pick another candidate (REPLAN), and a contract would block instead.
- A field that a value binding copies into an argument changes the argument (REFRESH). Never also watch it, pin it
  with an == condition, or put it in an equals or unchanged contract.
- Never watch a choice's candidate collection; other candidates matter only when the chosen item breaks.
- Point watches and contracts at the narrowest value the plan uses (one element or field), never a whole collection.

A ref is a string: "@slot/pointer" for a field of the item chosen for that slot (it follows the choice if the item
is replaced), or "uri#/pointer" for a field of one fixed source. A place is "uri" for a whole source or
"uri#/pointer" for a part of it. Pointers are JSON Pointers into the content shown for that source; for a slot,
into the chosen item. Examples: "@hotel/fields/price", "https://shop.example/items/42#/stock".
Every value is JSON text: "\\"예매 가능\\"", "300000", "true", "[\\"VIP석\\", \\"R석\\"]". Copy values exactly as the
sources write them, with the same types. Use only source URIs that appear in the input (sources or context). Write reasons and messages
briefly, in the language of the request."""


@dataclass
class PlanInput:
    """What the agent knew when it planned: the request, its plan, and the sources it read. declared says the
    sources are the basis the agent named for this plan (every one matters), not everything it happened to read."""
    request: str
    plan: dict
    observed: Sequence[SourceSnapshot] = ()
    tools: Sequence[dict] = ()
    context: str = ""
    declared: bool = False


@dataclass
class Preprocessed:
    registration: dict
    usage: list[dict] = field(default_factory=list)
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.registration.get("invalid")


def _shown(snap: SourceSnapshot) -> str:
    doc = engine.document(snap)
    if isinstance(doc, list) and len(doc) > MAX_LIST:
        doc = doc[:MAX_LIST] + [f"(... {len(doc) - MAX_LIST} more elements with the same shape)"]
    if isinstance(doc, str):
        # Text that is not JSON is shown with line numbers, so a watch can name the lines the plan relies on.
        text = "\n".join(f"{n}\t{line}" for n, line in enumerate(engine.text_lines(doc), 1))
    else:
        text = json.dumps(doc, ensure_ascii=False)
    if len(text) > MAX_SOURCE_CHARS:
        text = text[:MAX_SOURCE_CHARS] + f"\n(... cut, {len(text) - MAX_SOURCE_CHARS} more characters)"
    return text


def prompt(inp: PlanInput) -> str:
    steps = [{"step": i, **s} for i, s in enumerate(inp.plan.get("steps") or [])]
    plan = {"choices": inp.plan.get("choices") or {}, "steps": steps}
    parts = [f"<request>\n{inp.request.strip()}\n</request>",
             f"<plan>\n{json.dumps(plan, ensure_ascii=False, indent=1)}\n</plan>"]
    if inp.tools:
        parts.append(f"<actions>\n{json.dumps(list(inp.tools), ensure_ascii=False, indent=1)}\n</actions>")
    sources = "\n".join(f'<source uri="{s.uri}">\n{_shown(s)}\n</source>' for s in inp.observed)
    parts.append(f"<sources_read>\n{sources}\n</sources_read>")
    if inp.context.strip():
        parts.append(f"<context>\n{inp.context.strip()}\n</context>")
    return "\n\n".join(parts)


def _repair(raw: Any, problems: list[str]) -> str:
    listed = "\n".join(f"- {p}" for p in problems)
    return (f"\n\n<previous_answer>\n{json.dumps(raw, ensure_ascii=False, default=str)}\n</previous_answer>\n\n"
            f"<problems>\nChecking the previous answer against the sources found these problems. Answer again in "
            f"full, fixing them; keep the parts that were right.\n{listed}\n</problems>")


def _unruled(spec: dict, inp: PlanInput, registry: SourceRegistry) -> list[str]:
    """The declared sources that no rule names, choice collections included."""
    if not inp.declared:
        return []

    def norm(uri: str) -> str:
        try:
            return registry.normalize(uri)
        except (OSError, ValueError):
            return uri

    ruled = {norm(u) for u in engine.rule_sources(spec)}
    out: list[str] = []
    for snap in inp.observed:
        uri = norm(snap.uri)
        if uri not in ruled and uri not in out:
            out.append(uri)
    return out


def _finish(best: tuple[dict, dict, list[str]], inp: PlanInput, registry: SourceRegistry,
            today: str | None) -> tuple[dict, list[str], list[str]]:
    """The last answer without errors, with every declared source no rule names watched whole."""
    spec, registration, warnings = best
    unruled = _unruled(spec, inp, registry)
    if not unruled:
        return registration, [], warnings
    first = len(spec["watches"])
    spec = {**spec, "watches": spec["watches"] + [{"source": u, "path": "", "reason": WHOLE} for u in unruled]}
    try:
        registration, errors, warnings = engine.register(spec, inp.plan, registry, inp.observed, today=today)
    except Exception as exc:  # Registering the same answer again failed: block rather than drop the watches.
        errors, warnings = [f"등록 중 오류: {exc}"], []
    if errors:
        return engine.invalid(inp.plan, errors), errors, []
    # The added watches are PeekIt's, not the model's: drop the advice written for the model (a whole list watched).
    added = {f"watches[{i}]" for i in range(first, len(spec["watches"]))}
    warnings = [w for w in warnings if w.split(":", 1)[0] not in added] + [WATCHED.format(uri=u) for u in unruled]
    registration["warnings"] = warnings
    return registration, [], warnings


def preprocess(inp: PlanInput, registry: SourceRegistry, llm, *, attempts: int = 2,
               today: str | None = None) -> Preprocessed:
    """Ask the model for the plan's rules and register them. Never raises for a bad answer: it blocks instead."""
    out = Preprocessed(registration=engine.invalid(inp.plan, ["전처리를 하지 않음"]))
    best: tuple[dict, dict, list[str]] | None = None
    feedback = ""
    for n in range(1, attempts + 1):
        out.attempts = n
        try:
            raw, usage = llm.structured(SYSTEM, prompt(inp) + feedback, SCHEMA)
        except LLMError as exc:
            if exc.usage:
                out.usage.append(exc.usage)
            out.errors = [f"내부 LLM 호출 실패: {exc}"]
            continue
        except Exception as exc:  # A provider that fails some other way must still not let the plan through.
            out.errors = [f"내부 LLM 호출 실패: {type(exc).__name__}: {exc}"]
            continue
        out.usage.append(usage)
        try:
            spec = normalize(raw)
        except SpecError as exc:
            out.errors = [str(exc)]
            feedback = _repair(raw, out.errors)
            continue
        except Exception as exc:  # A shape normalize() did not foresee is a wrong answer too, never a crash.
            out.errors = [f"답을 읽을 수 없음: {type(exc).__name__}: {exc}"]
            feedback = _repair(raw, out.errors)
            continue
        try:
            registration, errors, warnings = engine.register(spec, inp.plan, registry, inp.observed, today=today)
        except Exception as exc:  # A source the answer named could not be read: ask again, then block.
            out.errors = [f"등록 중 오류: {exc}"]
            feedback = _repair(raw, out.errors)
            continue
        hints = [UNRULED.format(uri=u) for u in _unruled(spec, inp, registry)]
        if not errors:
            best = (spec, registration, warnings)
            if not warnings and not hints:
                break
        out.errors = errors
        feedback = _repair(raw, errors + warnings + hints)
    if best is None:
        out.registration = engine.invalid(inp.plan, out.errors or ["전처리 결과가 없음"])
    else:
        out.registration, out.errors, out.warnings = _finish(best, inp, registry, today)
    out.registration["preprocess"] = {"attempts": out.attempts, "usage": out.usage, "warnings": out.warnings,
                                      "errors": out.errors}
    return out
