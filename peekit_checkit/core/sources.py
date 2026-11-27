"""Source provider abstraction for PeekIt evidence checking.

Any local or external source implements SourceProvider (peek/read/observe) and is
dispatched by URI scheme through SourceRegistry. Local workspace paths without a
scheme default to LocalFileSource so existing FileRef callers stay compatible.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from .evidence import (
    FileRef,
    file_name,
    file_version,
    fingerprint,
    observed_version,
    validate_pointer,
)

SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]+)://")
PeekStatus = Literal["ok", "missing", "versionless"]


@dataclass(frozen=True)
class SourceRef:
    """Dependency on any registered source URI, optionally narrowed by a JSON Pointer."""
    uri: str
    pointer: str | None = None
    use: str = "value"

    def __post_init__(self):
        if not isinstance(self.uri, str) or not self.uri.strip():
            raise ValueError("근거 소스 URI가 필요합니다.")
        if self.use not in ("value", "condition"):
            raise ValueError("근거 용도는 value 또는 condition입니다.")
        validate_pointer(self.pointer)


def to_source_ref(ref: FileRef | SourceRef | dict[str, Any]) -> SourceRef:
    if isinstance(ref, SourceRef):
        return ref
    if isinstance(ref, FileRef):
        return SourceRef(uri=ref.path, pointer=ref.pointer, use=ref.use)
    if isinstance(ref, dict):
        uri = ref.get("uri") if "uri" in ref else ref.get("path")
        return SourceRef(uri=uri, pointer=ref.get("pointer"), use=ref.get("use", "value"))
    raise TypeError(f"지원하지 않는 근거 참조 형식입니다: {type(ref).__name__}")


@dataclass(frozen=True)
class PeekResult:
    """Result of a lightweight metadata check (Peek) without downloading full content."""
    status: PeekStatus
    version: str | None = None
    detail: str = ""

    def __post_init__(self):
        if self.status not in ("ok", "missing", "versionless"):
            raise ValueError(f"알 수 없는 Peek 상태입니다: {self.status}")
        if self.status == "ok" and (not isinstance(self.version, str) or not self.version):
            raise ValueError("ok 상태의 PeekResult에는 비어 있지 않은 version이 필요합니다.")


@dataclass(frozen=True)
class SourceSnapshot:
    """Full content read from a source along with its canonical URI and version."""
    uri: str
    version: str
    data: bytes
    content_type: str = "application/octet-stream"
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class SourceProvider(Protocol):
    """Common interface implemented by local and external evidence sources."""
    schemes: tuple[str, ...]

    def normalize(self, uri: str) -> str:
        """Return a canonical identifier for the given URI."""
        ...

    def peek(self, uri: str) -> PeekResult:
        """Check version metadata cheaply without fetching full content if possible."""
        ...

    def read(self, uri: str) -> SourceSnapshot:
        """Fetch full bytes and version from the source."""
        ...

    def observe(self, uri: str, content: str | None) -> str | None:
        """Verify caller-observed text against the current source and return its version."""
        ...


class LocalFileSource:
    """Workspace-scoped local file provider preserving OutsideWorkspace boundaries."""
    schemes: tuple[str, ...] = ("file",)

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("작업 폴더가 필요합니다.")

    def _raw_path(self, uri: str) -> str:
        if uri.lower().startswith("file://"):
            return uri[7:]
        return uri

    def normalize(self, uri: str) -> str:
        return file_name(self.root, self._raw_path(uri))

    def peek(self, uri: str) -> PeekResult:
        name = self.normalize(uri)
        version = file_version(self.root / name)
        if version is None:
            return PeekResult("missing")
        return PeekResult("ok", version)

    def read(self, uri: str) -> SourceSnapshot:
        name = self.normalize(uri)
        path = self.root / name
        if not path.is_file():
            raise ValueError(f"근거를 읽을 수 없습니다: {name}")
        data = path.read_bytes()
        return SourceSnapshot(uri=name, version=fingerprint(data), data=data)

    def observe(self, uri: str, content: str | None) -> str | None:
        name = self.normalize(uri)
        return observed_version(self.root / name, content)


class SourceRegistry:
    """Dispatches source URIs to registered SourceProvider instances by scheme."""

    def __init__(self, providers: tuple[SourceProvider, ...] | list[SourceProvider] = (),
                 *, default: SourceProvider | None = None):
        self._providers: dict[str, SourceProvider] = {}
        self._default: SourceProvider | None = None
        for provider in providers:
            self.register(provider)
        if default is not None:
            self.register(default, default=True)

    def register(self, provider: SourceProvider, *, default: bool = False) -> None:
        for scheme in provider.schemes:
            key = scheme.lower()
            if not key:
                raise ValueError("소스 스킴 이름이 비어 있습니다.")
            self._providers[key] = provider
        if default:
            self._default = provider

    def schemes(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))

    def resolve(self, uri: str) -> tuple[SourceProvider, str]:
        if not isinstance(uri, str) or not uri.strip():
            raise ValueError("근거 소스 URI가 필요합니다.")
        match = SCHEME_RE.match(uri)
        if match:
            scheme = match.group(1).lower()
            provider = self._providers.get(scheme)
            if provider is None:
                raise ValueError(f"지원하지 않는 소스 스킴입니다: {scheme}")
            return provider, provider.normalize(uri)
        if self._default is None:
            raise ValueError("기본 소스 프로바이더가 등록되지 않았습니다.")
        return self._default, self._default.normalize(uri)

    def supports(self, uri: str) -> bool:
        if not isinstance(uri, str) or not uri.strip():
            return False
        match = SCHEME_RE.match(uri)
        if match:
            return match.group(1).lower() in self._providers
        return self._default is not None

    def normalize(self, uri: str) -> str:
        _, canonical = self.resolve(uri)
        return canonical

    def peek(self, uri: str) -> PeekResult:
        provider, canonical = self.resolve(uri)
        return provider.peek(canonical)

    def read(self, uri: str) -> SourceSnapshot:
        provider, canonical = self.resolve(uri)
        return provider.read(canonical)

    def observe(self, uri: str, content: str | None) -> str | None:
        provider, canonical = self.resolve(uri)
        return provider.observe(canonical, content)
