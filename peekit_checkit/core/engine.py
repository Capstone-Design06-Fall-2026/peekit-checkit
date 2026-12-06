"""Register a plan's rules against what it saw, then Peek and Check them before the plan runs.

register() turns the preprocessed spec into dependencies: the version of every source a rule reads and the
value each rule saw. check() peeks those versions, re-reads only the sources that changed, and recomputes:

- a broken tool contract, or a broken condition with no other candidate: BLOCK
- a broken condition with candidates, a budget over its limit, a watched value that changed (for a line range of
  a text source: a line diff hunk that touches the range), or written text over a lowered length limit: REPLAN
- an action argument copied from a changed value: REFRESH (with the new arguments)
- otherwise KEEP

With a reviewer (review.py), check() also peeks the sources the agent read that no rule names, and hands every
changed source's diff to it after the rules. The reviewer only adds findings, so it can raise the verdict.

The engine uses only the standard library.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from .evidence import fingerprint, locate
from .linediff import touches
from .llm import LLMError
from .review import diff_lines
from .sources import SourceRegistry, SourceSnapshot
from .spec import TODAY, line_range

VERDICTS = ("KEEP", "REFRESH", "REPLAN", "BLOCK")
STRENGTH = {v: i for i, v in enumerate(VERDICTS)}
MAX_CANDS = 5
FORMAT = 1


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()


def is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def num(x: Any) -> Any:
    if isinstance(x, float):
        return int(x) if x.is_integer() else round(x, 6)
    return x


def same(a: Any, b: Any) -> bool:
    if is_num(a) and is_num(b):
        return abs(a - b) < 1e-9
    return a == b


def fmt(v: Any) -> str:
    if v is MISSING:
        return "(없음)"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def digest(value: Any) -> str:
    return fingerprint(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def document(snap: SourceSnapshot) -> Any:
    """A source's content as JSON when it parses, otherwise as text."""
    try:
        text = snap.data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return digest(snap.data.hex())
    try:
        return json.loads(text)
    except ValueError:
        return text.replace("\r\n", "\n")


def text_lines(text: str) -> list[str]:
    """A text document's lines as an editor numbers them: a final newline does not start another line."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def get(value: Any, path: str) -> Any:
    if value is MISSING:
        return MISSING
    try:
        return locate(value, path)
    except ValueError:
        return MISSING


def where_missing(doc: Any, path: str) -> str:
    """Where a pointer stops matching a document and what is there instead, for the repair round."""
    at, cur = "", doc
    for part in path.split("/")[1:] if path else []:
        nxt = get(cur, "/" + part)
        if nxt is MISSING:
            break
        at, cur = at + "/" + part, nxt
    here = at or "(전체)"
    if isinstance(cur, list):
        return f"{here}는 원소 {len(cur)}개의 목록이라 원소 번호(예: {at}/0/...)나 그 원소의 소스 URI를 가리켜야 함"
    if isinstance(cur, dict):
        return f"{here}의 키: {', '.join(map(str, list(cur)[:15]))}"
    return f"{here}는 값 {fmt(cur)}"


def short(path: str) -> str:
    return path.rsplit("/", 1)[-1] if path else "(전체)"


def name(uri: str) -> str:
    """A source's short display name: the last segment of a URI, or a workspace path as is."""
    return uri.rstrip("/").rsplit("/", 1)[-1] if "://" in uri else uri


def compare(v: Any, op: str, target: Any) -> bool:
    try:
        if op == "==":
            return same(v, target)
        if op == "!=":
            return not same(v, target)
        if op == ">=":
            return v >= target
        if op == "<=":
            return v <= target
        if op == ">":
            return v > target
        if op == "<":
            return v < target
        if op == "in":
            return isinstance(target, list) and any(same(v, t) for t in target)
        if op == "contains":
            return isinstance(v, list) and any(same(x, target) for x in v)
        if op == "len<=":
            return len(v) <= target
    except TypeError:
        return False
    return False


def test(v: Any, c: dict, today: str) -> str | None:
    """None when the value meets the condition, otherwise why not."""
    target = today if c["value"] == TODAY else c["value"]
    if v is MISSING:
        return f"{short(c['path'])} 없음"
    if not compare(v, c["op"], target):
        return f"{short(c['path'])}={fmt(v)} (조건 {c['op']} {fmt(target)})"
    return None


def satisfies(item: Any, conditions: Sequence[dict], today: str) -> tuple[bool, list[str]]:
    fails = [why for c in conditions if (why := test(get(item, c["path"]), c, today))]
    return not fails, fails


def ref_key(ref: dict) -> str:
    return (f"slot:{ref['slot']}" if ref["slot"] else f"source:{ref['source']}") + "#" + ref["path"]


def elements(container: Any) -> list[tuple[str, Any]]:
    if isinstance(container, list):
        return [(str(i), x) for i, x in enumerate(container)]
    if isinstance(container, dict):
        return [(k.replace("~", "~0").replace("/", "~1"), v) for k, v in container.items()]
    return []


def element_id(item: Any) -> Any:
    return item.get("id") if isinstance(item, dict) else None


class _Sources:
    """Peeks and reads each source at most once per call. Snapshots the agent saw take precedence."""

    def __init__(self, registry: SourceRegistry, observed: Sequence[SourceSnapshot] = ()):
        self.registry = registry
        self.snaps: dict[str, SourceSnapshot] = {}
        self.peeks: dict = {}
        self.docs: dict[str, Any] = {}
        for snap in observed:
            self.snaps[self.norm(snap.uri)] = snap

    def norm(self, uri: str) -> str:
        return self.registry.normalize(uri)

    def peek(self, uri: str):
        if uri not in self.peeks:
            self.peeks[uri] = self.registry.peek(uri)
        return self.peeks[uri]

    def snap(self, uri: str) -> SourceSnapshot:
        if uri not in self.snaps:
            self.snaps[uri] = self.registry.read(uri)
        return self.snaps[uri]

    def doc(self, uri: str) -> Any:
        if uri not in self.docs:
            self.docs[uri] = document(self.snap(uri))
        return self.docs[uri]


class _View:
    """Values as of now: the stored value for a source whose version did not change, a fresh read otherwise."""

    def __init__(self, spec: dict, sources: _Sources, changed: set[str] | None, base: dict):
        self.spec = spec
        self.sources = sources
        self.changed = changed            # None: everything counts as changed (registration)
        self.base = base
        self.choices = {c["slot"]: c for c in spec["choices"]}
        self.items: dict[str, Any] = {}

    def fresh(self, uri: str) -> bool:
        return self.changed is None or uri in self.changed

    def item(self, slot: str) -> Any:
        if slot not in self.items:
            c = self.choices[slot]
            try:
                self.items[slot] = get(self.sources.doc(c["item"]["source"]), c["item"]["path"])
            except (OSError, ValueError):
                self.items[slot] = MISSING
        return self.items[slot]

    def source_of(self, ref: dict) -> str:
        return self.choices[ref["slot"]]["item"]["source"] if ref["slot"] else ref["source"]

    def value(self, ref: dict, override: dict | None = None) -> Any:
        if ref["slot"] and override and ref["slot"] in override:
            return get(override[ref["slot"]], ref["path"])
        key = ref_key(ref)
        if not self.fresh(self.source_of(ref)) and key in self.base:
            return self.base[key]
        if ref["slot"]:
            return get(self.item(ref["slot"]), ref["path"])
        return get(self.sources.doc(ref["source"]), ref["path"])

    def total(self, override: dict | None = None) -> Any:
        budget = self.spec["budget"]
        total = 0
        for t in budget["terms"]:
            v = self.value(t["ref"], override)
            if not is_num(v):
                return MISSING
            total += v * t["times"]
        return num(total)

    def contract_holds(self, k: dict, override: dict | None = None, *, before: str | None = None) -> tuple[bool, str]:
        if k["type"] == "absent":
            want = {}
            for m in k["match"]:
                want[m["path"]] = self.value(m["ref"], override) if m["ref"] else m["value"]
            coll = get(self.sources.doc(k["collection"]["source"]), k["collection"]["path"])
            hits = [element_id(x) or key for key, x in elements(coll)
                    if all(same(get(x, p), v) for p, v in want.items())]
            return (False, f"{name(k['collection']['source'])}에 {', '.join(map(str, hits))} 있음") if hits else (True, "")
        cur = self.value(k["subject"], override)
        where = short(k["subject"]["path"])
        if cur is MISSING:
            return False, f"{where} 없음"
        if k["type"] == "equals":
            return (True, "") if same(cur, k["value"]) else (False, f"{where}={fmt(cur)} (기대 {fmt(k['value'])})")
        if before is not None and digest(cur) != before:
            return False, f"{where} 값이 계획 뒤에 바뀜 (지금 {fmt(cur)})"
        return True, ""


def _sources_of(spec: dict) -> list[str]:
    """Every source a rule reads. A choice's collection is read only when its condition breaks."""
    out: list[str] = []

    def add(uri):
        if uri and uri not in out:
            out.append(uri)

    for c in spec["choices"]:
        add(c["item"]["source"])
    for c in spec["conditions"]:
        add(c["source"])
    for w in spec["watches"]:
        add(w["source"])
    refs = [b[k] for b in spec["bindings"] for k in ("ref", "max_len") if b.get(k)]
    refs += [t["ref"] for t in (spec["budget"] or {}).get("terms", [])]
    for k in spec["contracts"]:
        if k["type"] == "absent":
            add(k["collection"]["source"])
            refs += [m["ref"] for m in k["match"] if m["ref"]]
        else:
            refs.append(k["subject"])
    for r in refs:
        add(r["source"])
    return out


def _refs(spec: dict) -> list[dict]:
    refs = [b[k] for b in spec["bindings"] for k in ("ref", "max_len") if b.get(k)]
    refs += [t["ref"] for t in (spec["budget"] or {}).get("terms", [])]
    for k in spec["contracts"]:
        refs += [m["ref"] for m in k.get("match", []) if m["ref"]] if k["type"] == "absent" else [k["subject"]]
    refs += [{"slot": "", "source": c["source"], "path": c["path"]} for c in spec["conditions"]]
    refs += [{"slot": c["slot"], "source": "", "path": x["path"]} for c in spec["choices"] for x in c["conditions"]]
    return refs


def _normalize_sources(spec: dict, norm: Callable[[str], str]) -> dict:
    spec = json.loads(json.dumps(spec))
    for c in spec["choices"]:
        c["item"]["source"] = norm(c["item"]["source"])
        c["collection"]["source"] = norm(c["collection"]["source"])
    for group in ("conditions", "watches"):
        for x in spec[group]:
            x["source"] = norm(x["source"])
    for r in _refs(spec):
        if r["source"]:
            r["source"] = norm(r["source"])
    for k in spec["contracts"]:
        if k["type"] == "absent":
            k["collection"]["source"] = norm(k["collection"]["source"])
    return spec


def invalid(plan: dict, reasons: list[str]) -> dict:
    """A registration that always blocks: preprocessing could not describe what the plan relies on."""
    return {"format": FORMAT, "plan": plan, "spec": None, "versions": {}, "invalid": list(reasons)}


def register(spec: dict, plan: dict, registry: SourceRegistry, observed: Sequence[SourceSnapshot] = (),
             *, today: str | None = None) -> tuple[dict, list[str], list[str]]:
    """Bind a normalized spec to the versions and values the plan saw. Returns (registration, errors, warnings).

    `plan` is {"steps": [{"action", "args"}], "choices": {slot: source uri}}. Observed snapshots are what the
    agent read; any other source a rule names is read now as the plan-time baseline.
    """
    today = today or date.today().isoformat()
    errors: list[str] = []
    warnings: list[str] = []
    sources = _Sources(registry, observed)
    steps = [s for s in plan.get("steps") or [] if isinstance(s, dict)]
    def norm(uri: str) -> str:
        try:
            return sources.norm(uri)
        except (OSError, ValueError) as exc:
            raise ValueError(f"소스 {uri!r}를 찾을 수 없음 ({exc}). 입력에 나온 소스 URI만 쓸 것") from exc

    try:
        spec = _normalize_sources(spec, norm)
    except (OSError, ValueError) as exc:
        return invalid(plan, [str(exc)]), [str(exc)], []

    versions: dict[str, str | None] = {}
    for uri in _sources_of(spec):
        try:
            versions[uri] = sources.snap(uri).version
        except (OSError, ValueError) as exc:
            errors.append(f"소스를 읽을 수 없음: {uri} ({exc})")
    if errors:
        return invalid(plan, errors), errors, warnings
    # What every source said at plan time, and the versions of sources the agent read that no rule names, so a
    # reviewer can see what changed.
    seen: dict[str, str | None] = {}
    for snap in observed:
        try:
            uri = sources.norm(snap.uri)
        except (OSError, ValueError):
            continue
        if uri not in versions:
            seen[uri] = snap.version
    docs = {uri: sources.doc(uri) for uri in [*versions, *seen]}

    planned = {}
    for slot, uri in (plan.get("choices") or {}).items():
        try:
            planned[slot] = sources.norm(uri)
        except (OSError, ValueError) as exc:
            errors.append(f"계획의 {slot} 선택을 소스로 찾을 수 없음: {exc}")
    named = {c["slot"] for c in spec["choices"]}
    for slot in planned.keys() - named:
        errors.append(f"계획이 슬롯 {slot}에서 {planned[slot]}을(를) 골랐는데 choices에 없음")
    if planned:
        for slot in named - planned.keys():
            errors.append(f"choices의 슬롯 {slot}이(가) 계획의 선택에 없음 (계획 슬롯: {', '.join(planned)})")

    unknown = sorted({r["slot"] for r in _refs(spec) if r["slot"]} - named)
    if unknown:
        errors.append(f"choices에 없는 슬롯을 가리킴: {', '.join(unknown)} (슬롯: {', '.join(sorted(named)) or '없음'})")
    if errors:
        return invalid(plan, errors), errors, warnings

    view = _View(spec, sources, None, {})
    base: dict[str, Any] = {}
    for c in spec["choices"]:
        slot = c["slot"]
        if slot in planned and c["item"]["source"] != planned[slot]:
            errors.append(f"choices[{slot}].item이 계획이 고른 {planned[slot]}이(가) 아님")
            continue
        item = view.item(slot)
        if item is MISSING:
            errors.append(f"choices[{slot}].item 경로를 찾을 수 없음: {c['item']['source']}{c['item']['path']}")
            continue
        ok, fails = satisfies(item, c["conditions"], today)
        if not ok:
            errors.append(f"choices[{slot}]: 계획이 고른 항목이 조건을 만족하지 않음: {'; '.join(fails)}")
        coll = get(sources.doc(c["collection"]["source"]), c["collection"]["path"])
        if not elements(coll):
            errors.append(f"choices[{slot}].collection이 항목 목록이 아님: {c['collection']['source']}{c['collection']['path']}")
        if c["rank"]["order"] != "none" and not is_num(get(item, c["rank"]["path"])) \
                and not isinstance(get(item, c["rank"]["path"]), str):
            errors.append(f"choices[{slot}].rank: 고른 항목에 {c['rank']['path']} 값이 없음")
    for ref in _refs(spec):
        v = view.value(ref)
        if v is MISSING:
            doc = view.item(ref["slot"]) if ref["slot"] else sources.doc(ref["source"])
            errors.append(f"값을 찾을 수 없음: {ref['slot'] or ref['source']}{ref['path']} ({where_missing(doc, ref['path'])})")
        base[ref_key(ref)] = v
    for i, c in enumerate(spec["conditions"]):
        why = test(get(sources.doc(c["source"]), c["path"]), c, today)
        if why:
            errors.append(f"conditions[{i}] {c['source']}: 계획 시점에 이미 만족하지 않음: {why}")
    watches = []
    texts: dict[str, str] = {}      # plan-time text of sources watched by line, for the line diff at check time
    for i, w in enumerate(spec["watches"]):
        span = line_range(w["path"])
        if span:
            doc = sources.doc(w["source"])
            if not isinstance(doc, str):
                errors.append(f"watches[{i}]: 줄 범위 {w['path']}는 JSON이 아닌 텍스트 소스에만 쓸 수 있음 ({w['source']})")
            elif span[1] > len(text_lines(doc)):
                errors.append(f"watches[{i}]: {w['source']}는 {len(text_lines(doc))}줄이라 {w['path']}를 가리킬 수 없음")
            else:
                texts[w["source"]] = doc
            watches.append(None)
            continue
        v = get(sources.doc(w["source"]), w["path"])
        if v is MISSING:
            errors.append(f"watches[{i}] 경로를 찾을 수 없음: {w['source']}{w['path']} "
                          f"({where_missing(sources.doc(w['source']), w['path'])})")
        watches.append(digest(v) if v is not MISSING else None)

    bindings = []
    bound: dict[tuple[int, str], int] = {}
    for i, b in enumerate(spec["bindings"]):
        where = f"bindings[{i}] step {b['step']}.{b['arg']}"
        if (b["step"], b["arg"]) in bound:
            errors.append(f"{where}: bindings[{bound[(b['step'], b['arg'])]}]와 같은 인자에 걸림 (인자 하나에 근거 하나. "
                          f"여러 값을 엮은 인자는 묶지 말고 쓰인 필드를 watches에 둠)")
        bound.setdefault((b["step"], b["arg"]), i)
        if b["step"] >= len(steps):
            errors.append(f"{where}: 계획에 {b['step']}번 단계가 없음 (단계 {len(steps)}개)")
            bindings.append(None)
            continue
        args = steps[b["step"]].get("args") if isinstance(steps[b["step"]].get("args"), dict) else {}
        if b["arg"] not in args:
            errors.append(f"{where}: 계획의 이 단계에 그런 인자가 없음 (인자: {', '.join(args) or '없음'})")
        if b["kind"] == "value":
            v = view.value(b["ref"])
            v = num(v * b["times"]) if is_num(v) and b["times"] != 1 else v
            bindings.append(v)
            if b["arg"] in args and v is not MISSING and not _same_arg(args[b["arg"]], v):
                warnings.append(f"{where}: 근거 값 {fmt(v)}이(가) 계획의 인자 {fmt(args[b['arg']])}와 다름")
        elif b["kind"] == "total":
            if not spec["budget"]:
                errors.append(f"{where}: total 인자에는 budget이 필요함")
                bindings.append(None)
                continue
            v = view.total()
            bindings.append(v)
            if b["arg"] in args and not _same_arg(args[b["arg"]], v):
                warnings.append(f"{where}: 예산 총액 {fmt(v)}이(가) 계획의 인자 {fmt(args[b['arg']])}와 다름")
        else:
            lim = view.value(b["max_len"]) if b["max_len"] else None
            bindings.append(lim)
            text = args.get(b["arg"])
            if is_num(lim) and isinstance(text, str) and len(text) > lim:
                errors.append(f"{where}: 계획의 글({len(text)}자)이 이미 글자 수 제한 {fmt(lim)}을 넘음")

    total = None
    if spec["budget"]:
        total = view.total()
        if not is_num(total):
            errors.append("budget: 총액을 숫자로 계산할 수 없음")
        elif total > spec["budget"]["limit"]:
            errors.append(f"budget: 계획 시점 총액 {fmt(total)}이 이미 한도 {fmt(spec['budget']['limit'])}를 넘음")

    contracts = []
    for i, k in enumerate(spec["contracts"]):
        if not -1 <= k["step"] < len(steps):
            errors.append(f"contracts[{i}]: 계획에 {k['step']}번 단계가 없음")
        value = None
        if k["type"] == "unchanged":
            cur = view.value(k["subject"])
            value = digest(cur) if cur is not MISSING else None
        try:
            held, why = view.contract_holds(k, before=value)
        except (OSError, ValueError) as exc:
            held, why = False, str(exc)
        if not held:
            errors.append(f"contracts[{i}] {k['type']}: 계획 시점에 이미 지켜지지 않음 ({why})")
        if k["type"] == "absent":
            records = [x for _, x in elements(get(sources.doc(k["collection"]["source"]), k["collection"]["path"]))]
            for j, m in enumerate(k["match"]):
                if records and all(get(x, m["path"]) is MISSING for x in records):
                    warnings.append(f"contracts[{i}].match[{j}]: 목록의 어떤 항목에도 {m['path']}가 없음 "
                                    f"(항목의 키: {', '.join(map(str, records[0])) if isinstance(records[0], dict) else '없음'})")
        contracts.append({"held": held, "value": value})

    e, w = _contradictions(spec, sources)
    errors += e
    warnings += w
    item_ids = {c["slot"]: element_id(view.item(c["slot"])) for c in spec["choices"]}
    registration = {"format": FORMAT, "plan": {"steps": steps, "choices": dict(plan.get("choices") or {})},
                    "spec": spec, "versions": versions,
                    "base": {"values": base, "bindings": bindings, "total": total, "watches": watches,
                             "texts": texts, "contracts": contracts, "items": item_ids, "seen": seen, "docs": docs},
                    "warnings": warnings}
    if errors:
        registration["invalid"] = list(errors)
    return registration, errors, warnings


def _contradictions(spec: dict, sources: "_Sources") -> tuple[list[str], list[str]]:
    """Rules that defeat each other: a contract repeating a choice condition turns REPLAN into BLOCK, and a watch,
    == condition or contract on a value an argument copies turns REFRESH into REPLAN or BLOCK. Rules over a whole
    collection fire on changes to elements the plan does not use."""
    errors: list[str] = []
    warnings: list[str] = []
    choices = {c["slot"]: c for c in spec["choices"]}

    def place(ref: dict) -> tuple[str, str]:
        """(source, absolute pointer) of a ref; a slot ref resolves to the chosen item's source."""
        if ref["slot"]:
            item = choices[ref["slot"]]["item"]
            return item["source"], item["path"] + ref["path"]
        return ref["source"], ref["path"]

    def is_list(source: str, path: str) -> bool:
        try:
            return isinstance(get(sources.doc(source), path), list)
        except (OSError, ValueError):
            return False

    copied = {place(b["ref"]): i for i, b in enumerate(spec["bindings"]) if b["kind"] == "value" and b["ref"]}
    conditions = {(c["item"]["source"], c["item"]["path"] + x["path"]): (c["slot"], x["op"])
                  for c in spec["choices"] for x in c["conditions"]}
    candidates = {c["collection"]["source"]: c["slot"] for c in spec["choices"]}
    for i, k in enumerate(spec["contracts"]):
        if k["type"] == "absent":
            continue
        at = place(k["subject"])
        if at in conditions:
            errors.append(f"contracts[{i}]: choices[{conditions[at][0]}]의 조건 {at[1]}을 계약으로 되풀이함. 고른 항목이 "
                          f"조건을 어기면 다른 후보로 바꿔야 하는데(REPLAN) 계약이 막아 버림(BLOCK). 계약에서 뺄 것")
        if at in copied:
            errors.append(f"contracts[{i}]: bindings[{copied[at]}]가 인자로 옮기는 값 {at[0]}{at[1]}을 계약으로 묶음. 값이 "
                          f"바뀌면 새 값으로 실행해야 하는데(REFRESH) 계약이 막아 버림. 계약에서 뺄 것")
        if is_list(*at):
            warnings.append(f"contracts[{i}]: 목록 전체({at[0]}{at[1]})를 대상으로 함. 계획이 쓰는 원소의 필드만 가리킬 것")
    for slot, c in choices.items():
        item = c["item"]
        for x in c["conditions"]:
            at = (item["source"], item["path"] + x["path"])
            if x["op"] == "==" and at in copied:
                errors.append(f"choices[{slot}]: 조건 {x['path']} == 이 bindings[{copied[at]}]가 인자로 옮기는 값을 고정함. "
                              f"값이 바뀌면 새 값으로 실행해야 함(REFRESH). 요청이 그 값을 요구하지 않으면 조건에서 뺄 것")
    for i, c in enumerate(spec["conditions"]):
        at = (c["source"], c["path"])
        if c["op"] == "==" and at in copied:
            errors.append(f"conditions[{i}]: {at[0]}{at[1]} == 이 bindings[{copied[at]}]가 인자로 옮기는 값을 고정함. 값이 "
                          f"바뀌면 새 값으로 실행해야 함(REFRESH). 요청이 그 값을 요구하지 않으면 조건에서 뺄 것")
    for i, w in enumerate(spec["watches"]):
        at = (w["source"], w["path"])
        if w["source"] in candidates:
            errors.append(f"watches[{i}]: choices[{candidates[w['source']]}]의 후보 목록을 감시함. 다른 후보의 변화는 고른 "
                          f"항목이 조건을 어길 때만 봄. watches에서 뺄 것")
        elif at in copied:
            errors.append(f"watches[{i}]: bindings[{copied[at]}]가 인자로 옮기는 값을 감시함. 바뀌면 새 값으로 실행함"
                          f"(REFRESH). watches에서 뺄 것")
        elif any(src == at[0] and path.startswith(at[1] + "/") for src, path in copied):
            warnings.append(f"watches[{i}]: {at[0]}{at[1] or ''} 전체를 감시해 인자로 옮기는 필드가 바뀌어도 REPLAN이 남. "
                            f"그 필드 말고 계획이 기대는 필드만 감시할 것")
        elif is_list(*at):
            warnings.append(f"watches[{i}]: 목록 전체({at[0]}{at[1]})를 감시해 상관없는 원소가 바뀌어도 REPLAN이 남. "
                            f"계획이 쓰는 원소나 필드만 감시하고, 같은 일이 이미 되었는지(중복)는 absent 계약으로 볼 것")
    return errors, warnings


def _same_arg(planned: Any, value: Any) -> bool:
    if is_num(value) and isinstance(planned, str):
        try:
            return same(float(planned.replace(",", "")), value)
        except ValueError:
            return False
    if isinstance(planned, str) and isinstance(value, str):
        return planned.strip() == value.strip()
    return same(planned, value)


Review = Callable[[dict, dict], tuple[list[dict], dict]]


def check(registration: dict, registry: SourceRegistry, *, today: str | None = None,
          review: Review | None = None) -> dict:
    """Peek every dependency, re-read only what changed, and return the strongest verdict with its reasons.

    `review(plan, changes)` gets {source: diff lines, or None when the source is gone} for every changed source
    and returns (findings to add, a record of the call). It is called only when some content changed and the
    rules did not already block."""
    today = today or date.today().isoformat()
    findings: list[dict] = []

    def note(verdict, text, source="", path="", **extra):
        findings.append({"verdict": verdict, "text": text, "source": source, "path": path, **extra})

    if registration.get("invalid") or not registration.get("spec"):
        for why in registration.get("invalid") or ["등록된 규칙이 없음"]:
            note("BLOCK", f"전처리 실패: {why}")
        return _result(findings, 0, [], [])

    spec, base, plan = registration["spec"], registration["base"], registration["plan"]
    steps = plan.get("steps") or []
    sources = _Sources(registry)
    versions = registration["versions"]
    changed: set[str] = set()
    missing: set[str] = set()
    for uri, version in versions.items():
        try:
            peek = sources.peek(uri)
        except (OSError, ValueError) as exc:
            changed.add(uri)
            note("BLOCK", f"{uri}: 확인할 수 없음 ({exc})", uri)
            continue
        if peek.status == "missing":
            missing.add(uri)
            changed.add(uri)
        elif peek.status != "ok" or peek.version != version:
            changed.add(uri)
    seen = base.get("seen") or {} if review else {}
    for uri, version in seen.items():
        try:
            peek = sources.peek(uri)
        except (OSError, ValueError) as exc:
            changed.add(uri)
            note("BLOCK", f"{uri}: 확인할 수 없음 ({exc})", uri)
            continue
        if peek.status == "missing":
            missing.add(uri)
            changed.add(uri)
        elif peek.status != "ok" or peek.version != version:
            changed.add(uri)
    view = _View(spec, sources, changed, base["values"])

    def action(step: int) -> str:
        return str(steps[step].get("action")) if 0 <= step < len(steps) else "계획"

    try:
        result = _check(spec, base, steps, view, changed, missing, today, findings, note, action, versions)
    except (OSError, ValueError, RecursionError) as exc:
        note("BLOCK", f"확인 중 오류: {exc}")
        return _result(findings, len(versions), sorted(changed), [])
    if review is None or result["verdict"] == "BLOCK":
        return result
    order = [*versions, *seen]
    try:
        changes = {uri: None if uri in missing else diff_lines(base.get("docs", {}).get(uri), view.sources.doc(uri))
                   for uri in order if uri in changed}
    except (OSError, ValueError) as exc:
        note("BLOCK", f"변경 검토: 바뀐 내용을 읽을 수 없음 ({exc})")
        return _result(findings, len(versions), result["reread"], result["new_args"])
    if not any(lines is None or lines for lines in changes.values()):
        return result
    try:
        extra, record = review(plan, changes)
    except (LLMError, OSError, ValueError) as exc:
        note("BLOCK", f"변경 검토 실패: {exc}")
        out = _result(findings, len(versions), result["reread"], result["new_args"])
        out["review"] = {"error": str(exc), "usage": getattr(exc, "usage", None)}
        return out
    findings += extra
    out = _result(findings, len(order), [u for u in order if u in changed], result["new_args"])
    out["review"] = record
    return out


def _check(spec, base, steps, view, changed, missing, today, findings, note, action, versions):
    # A chosen item that disappeared or broke a condition needs another candidate.
    broken: dict[str, str] = {}
    for c in spec["choices"]:
        slot, src = c["slot"], c["item"]["source"]
        if src in missing:
            broken[slot] = f"{name(src)}이(가) 없어짐"
            continue
        if src in changed:
            item = view.item(slot)
            if item is MISSING:
                broken[slot] = f"{name(src)}에서 고른 항목이 없어짐"
                continue
            fails = satisfies(item, c["conditions"], today)[1]
        elif any(x["value"] == TODAY for x in c["conditions"]):
            fails = [why for x in c["conditions"]
                     if (why := test(view.value({"slot": slot, "source": "", "path": x["path"]}), x, today))]
        else:
            continue
        if fails:
            broken[slot] = f"{name(src)} " + ", ".join(fails)

    for c in spec["conditions"]:
        if c["source"] not in changed and c["value"] != TODAY:
            continue
        if c["source"] in missing:
            note("BLOCK", f"{name(c['source'])}: 조건의 근거가 사라짐", c["source"], c["path"])
            continue
        why = test(view.value({"slot": "", "source": c["source"], "path": c["path"]}), c, today)
        if why:
            note("BLOCK", f"{name(c['source'])}: {c['reason'] or '계획의 전제'} 조건이 깨짐 ({why}). 바꿀 후보가 없음",
                 c["source"], c["path"])

    for i, w in enumerate(spec["watches"]):
        if w["source"] not in changed:
            continue
        if w["source"] in missing:
            note("BLOCK", f"{name(w['source'])}: 계획의 근거가 사라짐", w["source"], w["path"])
            continue
        span = line_range(w["path"])
        if span:
            old, now = base.get("texts", {}).get(w["source"]), view.sources.doc(w["source"])
            if not isinstance(old, str) or not isinstance(now, str) or touches(text_lines(old), text_lines(now), *span):
                why = w["reason"] or "계획의 근거"
                note("REPLAN", f"{name(w['source'])} {span[0]}-{span[1]}번째 줄: {why}이(가) 바뀌어 이 부분을 다시 정해야 함",
                     w["source"], w["path"])
            continue
        v = get(view.sources.doc(w["source"]), w["path"])
        if v is MISSING or digest(v) != base["watches"][i]:
            why = w["reason"] or "계획의 근거"
            note("REPLAN", f"{name(w['source'])}{w['path']}: {why}이(가) 바뀌어 이 부분을 다시 정해야 함", w["source"], w["path"])

    for i, k in enumerate(spec["contracts"]):
        srcs = _contract_sources(k, view)
        if any(s in missing for s in srcs if not _is_item_source(s, view)):
            note("BLOCK", f"{action(k['step'])}: 계약을 확인할 근거가 사라짐", srcs[0])
            continue
        slots = _contract_slots(k)
        if any(s in broken and view.item(s) is MISSING for s in slots):
            continue
        before = base["contracts"][i]
        if before["held"] and not any(s in changed for s in srcs):
            continue
        held, why = view.contract_holds(k, before=before["value"])
        if not held:
            note("BLOCK", f"{action(k['step'])}: {k['message'] or k['type']} ({why})", srcs[0] if srcs else "")

    budget = spec["budget"]
    term_changed = budget and any(view.source_of(t["ref"]) in changed for t in budget["terms"])
    cur_total = view.total() if budget and term_changed and not broken else None
    total_changed = is_num(cur_total) and is_num(base["total"]) and not same(cur_total, base["total"])

    refresh: dict[int, dict] = {}
    where: dict[int, tuple[str, str]] = {}
    for i, b in enumerate(spec["bindings"]):
        if b["step"] >= len(steps):
            continue
        if b["kind"] == "value":
            ref = b["ref"]
            if ref["slot"] in broken or view.source_of(ref) not in changed:
                continue
            src = view.source_of(ref)
            v = MISSING if src in missing else view.value(ref)
            if v is MISSING:
                note("BLOCK", f"{action(b['step'])}.{b['arg']}: 인자의 근거 값이 사라짐 ({name(src)}{ref['path']})",
                     src, ref["path"])
                continue
            v = num(v * b["times"]) if is_num(v) and b["times"] != 1 else v
            if not same(v, base["bindings"][i]):
                refresh.setdefault(b["step"], {})[b["arg"]] = (base["bindings"][i], v)
                where.setdefault(b["step"], (src, ref["path"]))
        elif b["kind"] == "total":
            if total_changed:
                refresh.setdefault(b["step"], {})[b["arg"]] = (base["bindings"][i], cur_total)
        elif b["max_len"] and b["max_len"]["slot"] not in broken and view.source_of(b["max_len"]) in changed:
            lim, before = view.value(b["max_len"]), base["bindings"][i]
            text = (steps[b["step"]].get("args") or {}).get(b["arg"])
            if is_num(lim) and not same(lim, before) and isinstance(text, str) and len(text) > lim:
                note("REPLAN", f"{action(b['step'])}.{b['arg']}: 글자 수 제한 {fmt(before)} -> {fmt(lim)}, "
                               f"계획의 글이 {len(text)}자라 이 글만 다시 써야 함", view.source_of(b["max_len"]),
                     b["max_len"]["path"])
    new_args = []
    for step, diffs in sorted(refresh.items()):
        note("REFRESH", f"{action(step)}: " + ", ".join(f"{k} {fmt(o)} -> {fmt(n)}" for k, (o, n) in diffs.items()),
             *where.get(step, ("", "")), changes={k: n for k, (_, n) in diffs.items()})
        args = dict(steps[step].get("args") or {})
        args.update({k: n for k, (_, n) in diffs.items()})
        new_args.append({"step": step, "action": action(step), "args": args})

    for slot, why in broken.items():
        c = view.choices[slot]
        cands = _alternatives(spec, base, view, c, today)
        if cands:
            note("REPLAN", f"{slot}: {why}. {_cand_text(c, cands)}", c["item"]["source"], candidates=[
                str(element_id(x) or key) for key, x in cands])
        else:
            note("BLOCK", f"{slot}: {why}. 조건을 만족하는 다른 후보가 없음", c["item"]["source"])

    if budget and is_num(cur_total) and cur_total > budget["limit"]:
        found = False
        for slot in dict.fromkeys(t["ref"]["slot"] for t in budget["terms"]
                                  if t["ref"]["slot"] and view.source_of(t["ref"]) in changed):
            c = view.choices[slot]
            cands = _alternatives(spec, base, view, c, today)
            if cands:
                found = True
                note("REPLAN", f"예산: 총액 {fmt(cur_total)} > 한도 {fmt(budget['limit'])}. {slot} {_cand_text(c, cands)}",
                     c["item"]["source"])
        if not found:
            note("BLOCK", f"예산: 총액 {fmt(cur_total)} > 한도 {fmt(budget['limit'])}, 바꿀 후보가 없음")

    return _result(findings, len(versions), [u for u in versions if u in changed], new_args)


def _is_item_source(uri: str, view: _View) -> bool:
    return any(c["item"]["source"] == uri for c in view.choices.values())


def _contract_slots(k: dict) -> list[str]:
    if k["type"] == "absent":
        return [m["ref"]["slot"] for m in k["match"] if m["ref"] and m["ref"]["slot"]]
    return [k["subject"]["slot"]] if k["subject"]["slot"] else []


def _contract_sources(k: dict, view: _View) -> list[str]:
    if k["type"] == "absent":
        return [k["collection"]["source"]] + [view.source_of(m["ref"]) for m in k["match"] if m["ref"]]
    return [view.source_of(k["subject"])]


def _alternatives(spec: dict, base: dict, view: _View, choice: dict, today: str) -> list[tuple[str, Any]]:
    """Candidates for a broken choice: meet its conditions, keep the budget, and keep its slot's contracts."""
    slot = choice["slot"]
    current = base["items"].get(slot)
    coll = get(view.sources.doc(choice["collection"]["source"]), choice["collection"]["path"])
    item_path = choice["item"]["path"]
    same_source = choice["collection"]["source"] == choice["item"]["source"]
    budget = spec["budget"]
    out = []
    for key, x in elements(coll):
        if current is not None and element_id(x) == current:
            continue
        if current is None and same_source and f"{choice['collection']['path']}/{key}" == item_path:
            continue
        if not satisfies(x, choice["conditions"], today)[0]:
            continue
        if budget:
            total = view.total({slot: x})
            if not is_num(total) or total > budget["limit"]:
                continue
        broken = False
        for k in spec["contracts"]:
            if slot in _contract_slots(k):
                held, _ = view.contract_holds(k, {slot: x})
                if not held:
                    broken = True
                    break
        if not broken:
            out.append((key, x))
    order, path = choice["rank"]["order"], choice["rank"]["path"]
    if order == "none":
        return out
    # Numbers, then text, each best first; items without the field keep collection order at the end.
    groups = [[e for e in out if is_num(get(e[1], path))], [e for e in out if isinstance(get(e[1], path), str)]]
    ranked = [e for g in groups for e in sorted(g, key=lambda e: get(e[1], path), reverse=order == "max")]
    return ranked + [e for e in out if e not in ranked]


def _cand_text(choice: dict, cands: list[tuple[str, Any]]) -> str:
    order, path = choice["rank"]["order"], choice["rank"]["path"]
    shown = cands[:MAX_CANDS]
    if order == "none":
        body = ", ".join(str(element_id(x) or key) for key, x in shown)
        rule = ""
    else:
        body = ", ".join(f"{element_id(x) or key}({fmt(get(x, path))})" for key, x in shown)
        rule = f"({short(path)} {'낮은' if order == 'min' else '높은'} 순)"
    more = f" 외 {len(cands) - len(shown)}개" if len(cands) > len(shown) else ""
    return f"조건을 만족하는 후보{rule}: {body}{more}"


def _result(findings: list[dict], peeked: int, reread: list[str], new_args: list[dict]) -> dict:
    verdict = max((f["verdict"] for f in findings), key=STRENGTH.get, default="KEEP")
    pick = lambda code: [f["text"] for f in findings if f["verdict"] == code]  # noqa: E731
    return {"verdict": verdict, "findings": findings, "peeked": peeked, "reread": reread,
            "blocks": pick("BLOCK"), "replans": pick("REPLAN"), "refresh": pick("REFRESH"),
            "new_args": new_args if verdict != "BLOCK" else []}


TODO = {"KEEP": "계획대로 실행.",
        "REFRESH": "계획은 그대로 두고 바뀐 인자만 새 값으로 실행.",
        "REPLAN": "깨진 것만 다시 정하고 나머지는 계획대로 실행.",
        "BLOCK": "실행하지 말고 사용자에게 물을 것."}


def describe(result: dict, label: Callable[[str], str] = str, *, ask: str = "사용자에게 물을 것") -> str:
    """The verdict as the short text an agent reads before it acts."""
    verdict, reread = result["verdict"], [label(u) for u in result["reread"]]
    lines = [f"판정: {verdict}"]
    if result["peeked"]:
        if reread:
            lines.append(f"의존 항목 {result['peeked']}개의 버전을 보고 바뀐 {len(reread)}개({', '.join(reread)})만 다시 읽음.")
        else:
            lines.append(f"의존 항목 {result['peeked']}개의 버전이 모두 그대로임.")
    for x in result["blocks"] + result["replans"] + result["refresh"]:
        lines.append(f"- {x}")
    for na in result["new_args"]:
        lines.append(f"새 인자: {na['action']} {json.dumps(na['args'], ensure_ascii=False)}")
    if verdict == "KEEP" and reread:
        lines.append("조건, 예산, 계약, 실행 인자가 모두 그대로임.")
    todo = TODO[verdict].replace("사용자에게 물을 것", ask)
    if verdict == "REPLAN" and result["refresh"]:
        todo += " 바뀐 인자는 새 값으로."
    lines.append(f"할 일: {todo}")
    return "\n".join(lines)
