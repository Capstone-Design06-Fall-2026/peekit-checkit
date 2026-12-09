"""What preprocessing produces: the rules a plan depends on, as data the engine can check.

The LLM fills SCHEMA through structured outputs. Every field is required and no field is a union, because
the API limits optional and union-typed parameters. "Absent" is spelled as an empty string, a literal value
is JSON text, and a budget limit of 0 means no budget. References are strings rather than nested objects,
because the API refuses a schema whose compiled grammar is too large.

A ref names a value: "@room/fields/price" is a field of the item the plan chose for slot room (it follows the
choice), and "everyday://item/RM-03#/fields/price" is a field of one source. A place names a source and a
pointer in it ("uri#/pointer", or just "uri" for the whole value). Paths are JSON Pointers ("" is the whole
value). normalize() turns both into {"slot", "source", "path"} and {"source", "path"} for the engine.
A watch on a text source that is not JSON may name lines instead: "L12-L30" (or "L12"), as numbered when shown.
"""
from __future__ import annotations

import json
import re
from typing import Any

OPS = ("==", "!=", ">=", "<=", ">", "<", "in", "contains", "len<=")
ORDERS = ("min", "max", "none")
KINDS = ("value", "total", "text")
CONTRACTS = ("absent", "equals", "unchanged")
TODAY = "$today"
LINES_RE = re.compile(r"L([0-9]+)(?:-L?([0-9]+))?")

_STR = {"type": "string"}
_NUM = {"type": "number"}
_REF = {"type": "string", "description": "@슬롯/포인터(선택한 항목의 필드) 또는 소스URI#/포인터. 없으면 빈 문자열"}
_PLACE = {"type": "string", "description": "소스URI 또는 소스URI#/포인터"}
_VALUE = {"type": "string", "description": "비교할 값을 JSON으로 적은 글. 예: \"\\\"예매 가능\\\"\", \"300000\", \"true\", "
                                        "\"[\\\"VIP석\\\",\\\"R석\\\"]\""}
_COND = {"type": "object", "additionalProperties": False, "required": ["path", "op", "value"],
         "properties": {"path": _STR, "op": {"type": "string", "enum": list(OPS)}, "value": _VALUE}}

SCHEMA: dict = {
    "type": "object", "additionalProperties": False,
    "required": ["choices", "conditions", "watches", "bindings", "budget", "contracts"],
    "properties": {
        "choices": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["slot", "collection", "item", "conditions", "rank"],
            "properties": {
                "slot": _STR,
                "collection": _PLACE,
                "item": _PLACE,
                "conditions": {"type": "array", "items": _COND},
                "rank": {"type": "object", "additionalProperties": False, "required": ["order", "path"],
                         "properties": {"order": {"type": "string", "enum": list(ORDERS)}, "path": _STR}}}}},
        "conditions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["source", "path", "op", "value", "reason"],
            "properties": {"source": _STR, "path": _STR, "op": {"type": "string", "enum": list(OPS)},
                           "value": _VALUE, "reason": _STR}}},
        "watches": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["source", "path", "reason"],
            "properties": {"source": _STR, "path": {
                "type": "string", "description": "JSON Pointer. 줄 번호가 붙은 텍스트 소스면 줄 범위 L12-L30도 됨"},
                "reason": _STR}}},
        "bindings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["step", "arg", "kind", "ref", "times", "max_len"],
            "properties": {"step": {"type": "integer"}, "arg": _STR, "kind": {"type": "string", "enum": list(KINDS)},
                           "ref": _REF, "times": _NUM, "max_len": _REF}}},
        "budget": {"type": "object", "additionalProperties": False, "required": ["limit", "terms"],
                   "properties": {"limit": _NUM, "terms": {"type": "array", "items": {
                       "type": "object", "additionalProperties": False, "required": ["ref", "times"],
                       "properties": {"ref": _REF, "times": _NUM}}}}},
        "contracts": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["step", "type", "subject", "collection", "match", "value", "message"],
            "properties": {
                "step": {"type": "integer", "description": "계약이 걸린 계획 단계 번호. 모든 단계면 -1"},
                "type": {"type": "string", "enum": list(CONTRACTS)},
                "subject": _REF,
                "collection": _PLACE,
                "match": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["path", "value", "ref"],
                    "properties": {"path": _STR, "value": _VALUE, "ref": _REF}}},
                "value": _VALUE, "message": _STR}}},
    },
}


class SpecError(ValueError):
    pass


_TYPES = {"object": "객체", "array": "목록", "string": "글", "integer": "정수", "number": "숫자"}


def _kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "참/거짓"
    return {dict: "객체", list: "목록", str: "글", int: "정수", float: "숫자"}.get(type(value), type(value).__name__)


def shape(value: Any, node: dict = SCHEMA, where: str = "") -> list[str]:
    """Where an answer breaks the schema's types and enums. Structured outputs keep them through the APIs, but a
    CLI, the session model or an older model may not, and a wrong shape must be a SpecError, never a crash. A
    missing field is left to normalize(), which reads it as absent."""
    kind = node.get("type")
    fits = {"object": isinstance(value, dict), "array": isinstance(value, list), "string": isinstance(value, str),
            "integer": type(value) is int,
            "number": isinstance(value, (int, float)) and not isinstance(value, bool)}.get(kind, True)
    if not fits:
        return [f"{where or '답'}: {_TYPES[kind]} 형식이어야 함 (지금 {_kind(value)})"]
    if "enum" in node and value not in node["enum"]:
        return [f"{where or '답'}: {', '.join(node['enum'])} 가운데 하나여야 함 (지금 {value!r})"]
    problems: list[str] = []
    if kind == "object":
        for key, sub in node.get("properties", {}).items():
            if key in value:
                problems += shape(value[key], sub, f"{where}.{key}" if where else key)
    elif kind == "array":
        for i, item in enumerate(value):
            problems += shape(item, node["items"], f"{where}[{i}]")
    return problems


def literal(text: Any, where: str) -> Any:
    """Decode a JSON-text value. "$today" stays a marker the engine resolves when it checks."""
    if not isinstance(text, str):
        raise SpecError(f"{where}: 값은 JSON 글이어야 합니다.")
    try:
        value = json.loads(text)
    except ValueError:
        raise SpecError(f"{where}: JSON으로 읽을 수 없는 값입니다: {text}") from None
    if isinstance(value, dict) or (isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value)):
        raise SpecError(f"{where}: 값은 글, 숫자, 참/거짓, null이나 그 목록이어야 합니다.")
    return value


def _pointer(path: Any, where: str) -> str:
    if not isinstance(path, str) or (path and not path.startswith("/")):
        raise SpecError(f"{where}: 경로는 /로 시작하는 JSON Pointer여야 합니다: {path!r}")
    return path


def line_range(path: str) -> tuple[int, int] | None:
    """(first, last) line of a normalized line-range path, 1-based and inclusive; None for a JSON Pointer."""
    m = LINES_RE.fullmatch(path)
    return (int(m.group(1)), int(m.group(2) or m.group(1))) if m else None


def _watch_path(path: Any, where: str) -> str:
    if isinstance(path, str) and path.startswith("L"):
        span = line_range(path)
        if not span or not 1 <= span[0] <= span[1]:
            raise SpecError(f"{where}: 줄 범위는 L12-L30이나 L12 형식이고, 1번째 줄부터 앞에서 뒤로 셉니다: {path!r}")
        return f"L{span[0]}-L{span[1]}"
    return _pointer(path, where)


def _split(text: str) -> tuple[str, str]:
    """"uri#/pointer" -> (uri, pointer). The pointer starts at the first "#" followed by "/" or the end."""
    for i, ch in enumerate(text):
        if ch == "#" and text[i + 1:i + 2] in ("", "/"):
            return text[:i], text[i + 1:]
    return text, ""


def _ref(ref: Any, where: str, *, optional: bool = False) -> dict | None:
    if not isinstance(ref, str):
        raise SpecError(f"{where}: 참조는 \"@슬롯/포인터\"나 \"소스URI#/포인터\" 글이어야 합니다.")
    ref = ref.strip()
    if not ref:
        if optional:
            return None
        raise SpecError(f"{where}: 참조가 비어 있습니다.")
    if ref.startswith("@"):
        slot, sep, rest = ref[1:].partition("/")
        if not slot:
            raise SpecError(f"{where}: 슬롯 이름이 비어 있습니다: {ref!r}")
        return {"slot": slot, "source": "", "path": sep + rest}
    source, path = _split(ref)
    if not source:
        raise SpecError(f"{where}: 소스 URI가 비어 있습니다: {ref!r}")
    return {"slot": "", "source": source, "path": _pointer(path, where)}


def _place(obj: Any, where: str, *, optional: bool = False) -> dict | None:
    if not isinstance(obj, str) or not obj.strip():
        if optional and not obj:
            return None
        raise SpecError(f"{where}: \"소스URI\"나 \"소스URI#/포인터\"가 필요합니다.")
    if obj.strip().startswith("@"):
        raise SpecError(f"{where}: 슬롯이 아니라 소스 URI를 적어야 합니다: {obj!r}")
    source, path = _split(obj.strip())
    return {"source": source, "path": _pointer(path, where)}


def _source(obj: Any, where: str, path=_pointer) -> dict:
    """The separate source and path fields of a condition or watch."""
    if not isinstance(obj, dict) or not obj.get("source"):
        raise SpecError(f"{where}: source가 비어 있습니다.")
    return {"source": obj["source"], "path": path(obj.get("path", ""), where)}


def _number(x: Any, where: str, default: float = 1) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise SpecError(f"{where}: 숫자가 필요합니다.")
    return x if x else default


def normalize(raw: Any) -> dict:
    """Decode literals and drop "absent" placeholders. Raises SpecError for shapes the schema cannot rule out."""
    if not isinstance(raw, dict):
        raise SpecError("전처리 결과가 객체가 아닙니다.")
    problems = shape(raw)
    if problems:
        more = f" (외 {len(problems) - 8}곳)" if len(problems) > 8 else ""
        raise SpecError("답의 형식이 스키마와 다름: " + "; ".join(problems[:8]) + more)
    out: dict = {"choices": [], "conditions": [], "watches": [], "bindings": [], "budget": None, "contracts": []}
    slots = set()
    for i, c in enumerate(raw.get("choices") or []):
        where = f"choices[{i}]"
        slot = c.get("slot")
        if not isinstance(slot, str) or not slot or slot in slots:
            raise SpecError(f"{where}: 슬롯 이름이 비었거나 겹칩니다.")
        slots.add(slot)
        rank = c.get("rank") or {}
        order = rank.get("order", "none")
        if order not in ORDERS:
            raise SpecError(f"{where}.rank: order는 min, max, none 가운데 하나입니다.")
        path = _pointer(rank.get("path", ""), f"{where}.rank")
        if order != "none" and not path:
            raise SpecError(f"{where}.rank: min, max에는 비교할 필드 경로가 필요합니다.")
        out["choices"].append({
            "slot": slot, "collection": _place(c.get("collection"), f"{where}.collection"),
            "item": _place(c.get("item"), f"{where}.item"),
            "conditions": [_condition(x, f"{where}.conditions[{j}]") for j, x in enumerate(c.get("conditions") or [])],
            "rank": {"order": order, "path": path if order != "none" else ""}})
    for i, c in enumerate(raw.get("conditions") or []):
        where = f"conditions[{i}]"
        place = _source(c, where)
        out["conditions"].append({**place, **_condition(c, where), "reason": str(c.get("reason") or "")})
    for i, w in enumerate(raw.get("watches") or []):
        out["watches"].append({**_source(w, f"watches[{i}]", _watch_path), "reason": str(w.get("reason") or "")})
    for i, b in enumerate(raw.get("bindings") or []):
        where = f"bindings[{i}]"
        kind = b.get("kind")
        if kind not in KINDS:
            raise SpecError(f"{where}: kind는 value, total, text 가운데 하나입니다.")
        step = b.get("step")
        if type(step) is not int or step < 0:
            raise SpecError(f"{where}: step은 0 이상의 정수입니다.")
        if not isinstance(b.get("arg"), str) or not b["arg"]:
            raise SpecError(f"{where}: 인자 이름이 비어 있습니다.")
        out["bindings"].append({
            "step": step, "arg": b["arg"], "kind": kind,
            "ref": _ref(b.get("ref"), f"{where}.ref") if kind == "value" else None,
            "times": _number(b.get("times", 1), f"{where}.times") if kind == "value" else 1,
            "max_len": _ref(b.get("max_len"), f"{where}.max_len", optional=True) if kind == "text" else None})
    budget = raw.get("budget") or {}
    limit = budget.get("limit", 0)
    if isinstance(limit, (int, float)) and not isinstance(limit, bool) and limit > 0:
        terms = [{"ref": _ref(t.get("ref"), f"budget.terms[{j}].ref"),
                  "times": _number(t.get("times", 1), f"budget.terms[{j}].times")}
                 for j, t in enumerate(budget.get("terms") or [])]
        if not terms:
            raise SpecError("budget: 한도가 있으면 더할 항목(terms)이 필요합니다.")
        out["budget"] = {"limit": limit, "terms": terms}
    for i, c in enumerate(raw.get("contracts") or []):
        where = f"contracts[{i}]"
        typ = c.get("type")
        if typ not in CONTRACTS:
            raise SpecError(f"{where}: type은 absent, equals, unchanged 가운데 하나입니다.")
        step = c.get("step", -1)
        if type(step) is not int or step < -1:
            raise SpecError(f"{where}: step은 단계 번호나 -1입니다.")
        item = {"step": step, "type": typ, "message": str(c.get("message") or "")}
        if typ == "absent":
            item["collection"] = _place(c.get("collection"), f"{where}.collection")
            match = []
            for j, m in enumerate(c.get("match") or []):
                mw = f"{where}.match[{j}]"
                ref = _ref(m.get("ref"), f"{mw}.ref", optional=True)
                entry = {"path": _pointer(m.get("path", ""), mw), "ref": ref}
                entry["value"] = None if ref else literal(m.get("value"), f"{mw}.value")
                match.append(entry)
            if not match:
                raise SpecError(f"{where}: absent 계약에는 match 조건이 필요합니다.")
            item["match"] = match
        else:
            item["subject"] = _ref(c.get("subject"), f"{where}.subject")
            if typ == "equals":
                item["value"] = literal(c.get("value"), f"{where}.value")
        out["contracts"].append(item)
    return out


def _condition(c: Any, where: str) -> dict:
    if not isinstance(c, dict):
        raise SpecError(f"{where}: 조건 형식이 아닙니다.")
    if c.get("op") not in OPS:
        raise SpecError(f"{where}: 모르는 연산입니다: {c.get('op')}")
    return {"path": _pointer(c.get("path", ""), where), "op": c["op"], "value": literal(c.get("value"), where)}
