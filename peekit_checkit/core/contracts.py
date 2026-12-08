"""Tool contracts: conditions a tool owner attaches to an action, checked right before it runs.

The three kinds follow the benchmark contracts in world.py, applied to registered sources:
  equals    - the value at `pointer` must equal `value` (e.g. a posting is still open)
  unchanged - the value at `pointer` must be what it was when the plan was made
  absent    - no element of the array at `pointer` may match `match` (e.g. no duplicate application)
A violated contract, or a source that cannot be read, is BLOCK.

capture() records each source version at plan time. check() Peeks first: a contract that held at that
version still holds while the version is the same, so only changed sources are read again.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .evidence import fingerprint, locate, validate_pointer
from .sources import PeekResult, SourceRegistry, SourceSnapshot

CONTRACT_TYPES = ("equals", "unchanged", "absent")


@dataclass(frozen=True)
class ToolContract:
    type: str
    uri: str
    pointer: str = ""
    value: Any = None
    match: dict[str, Any] = field(default_factory=dict)
    message: str = ""

    def __post_init__(self):
        if self.type not in CONTRACT_TYPES:
            raise ValueError(f"알 수 없는 계약 종류입니다: {self.type}")
        if not isinstance(self.uri, str) or not self.uri.strip():
            raise ValueError("계약을 확인할 소스 URI가 필요합니다.")
        validate_pointer(self.pointer)
        if self.type == "absent" and (not isinstance(self.match, dict) or not self.match):
            raise ValueError("absent 계약에는 match 조건이 필요합니다.")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ToolContract":
        return cls(type=data.get("type"), uri=data.get("uri"), pointer=data.get("pointer", ""),
                   value=data.get("value"), match=data.get("match") or {}, message=data.get("message", ""))


def _digest(value) -> str:
    return fingerprint(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8"))


def _violation(contract: ToolContract, snap: SourceSnapshot, before: str | None) -> str | None:
    """Why the contract fails against this snapshot, or None when it holds."""
    current = locate(json.loads(snap.data), contract.pointer)
    where = contract.pointer or "/"
    if contract.type == "equals":
        if current != contract.value:
            shown = json.dumps(current, ensure_ascii=False)
            return f"{where} = {shown} (기대 {json.dumps(contract.value, ensure_ascii=False)})"
        return None
    if contract.type == "unchanged":
        if before is None:
            return "계획 시점의 기준값이 없습니다."
        return f"{where} 값이 계획 이후 바뀌었습니다." if _digest(current) != before else None
    if not isinstance(current, list):
        raise ValueError("absent 계약은 목록을 가리켜야 합니다.")
    for index, item in enumerate(current):
        if isinstance(item, dict) and all(k in item and item[k] == v for k, v in contract.match.items()):
            return f"이미 같은 항목이 있습니다: {where.rstrip('/')}/{index}"
    return None


class _Sources:
    """Peeks and reads each source at most once per call so every contract sees the same state."""

    def __init__(self, registry: SourceRegistry):
        self.registry = registry
        self.peeks: dict[str, PeekResult] = {}
        self.snaps: dict[str, SourceSnapshot] = {}

    def peek(self, uri: str) -> PeekResult:
        name = self.registry.normalize(uri)
        if name not in self.peeks:
            self.peeks[name] = self.registry.peek(name)
        return self.peeks[name]

    def read(self, uri: str) -> SourceSnapshot:
        name = self.registry.normalize(uri)
        if name not in self.snaps:
            self.snaps[name] = self.registry.read(name)
        return self.snaps[name]


def capture(registry: SourceRegistry, contracts: Sequence[ToolContract]) -> list[dict]:
    """Plan-time baseline per contract: source version, whether it held, and the value for `unchanged`."""
    sources = _Sources(registry)
    baselines = []
    for contract in contracts:
        snap = sources.read(contract.uri)
        value = _digest(locate(json.loads(snap.data), contract.pointer)) if contract.type == "unchanged" else None
        try:
            held = _violation(contract, snap, value) is None
        except (ValueError, RecursionError):
            held = False
        baselines.append({"version": snap.version, "held": held, "value": value})
    return baselines


def check(registry: SourceRegistry, contracts: Sequence[ToolContract],
          baselines: Sequence[dict | None] | None = None) -> dict:
    """Return {"verdict": "KEEP" | "BLOCK", "changes": [...]} for the current state of each source."""
    if baselines is not None and len(baselines) != len(contracts):
        raise ValueError("계약과 기준값의 개수가 다릅니다.")
    sources = _Sources(registry)
    changes = []
    for index, contract in enumerate(contracts):
        base = baselines[index] if baselines is not None else None
        why = None
        try:
            peek = sources.peek(contract.uri)
            if peek.status == "missing":
                why = "계약을 확인할 근거가 사라졌습니다."
            elif not (base and base["held"] and peek.status == "ok" and peek.version == base["version"]):
                why = _violation(contract, sources.read(contract.uri), base["value"] if base else None)
        except Exception as exc:  # A contract that cannot be checked blocks (fail-safe).
            why = str(exc)
        if why:
            change = {"verdict": "BLOCK", "path": contract.uri, "contract": contract.type, "reason": why}
            if contract.pointer:
                change["pointer"] = contract.pointer
            if contract.message:
                change["message"] = contract.message
            changes.append(change)
    return {"verdict": "BLOCK" if changes else "KEEP", "changes": changes}
