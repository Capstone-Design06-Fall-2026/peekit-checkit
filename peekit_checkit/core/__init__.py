from collections.abc import Sequence
from pathlib import Path

from .contracts import ToolContract, capture as capture_contracts, check as check_contracts
from .evidence import FileRef
from .github_source import GitHubSource
from .http_source import HttpSource
from .sources import LocalFileSource, PeekResult, SourceProvider, SourceRef, SourceRegistry, SourceSnapshot
from .webdav_source import WebDavCalendarSource
from .workspace import Workspace


def default_registry(
    root: str | Path,
    *,
    http: HttpSource | None = None,
    github: GitHubSource | None = None,
    webdav: WebDavCalendarSource | None = None,
    extra: Sequence[SourceProvider] = (),
) -> SourceRegistry:
    """Build a SourceRegistry with LocalFileSource as default plus built-in external providers."""
    providers: list[SourceProvider] = [
        http if http is not None else HttpSource(),
        github if github is not None else GitHubSource(),
        webdav if webdav is not None else WebDavCalendarSource(),
        *extra,
    ]
    return SourceRegistry(providers, default=LocalFileSource(root))


__all__ = [
    "FileRef",
    "GitHubSource",
    "HttpSource",
    "LocalFileSource",
    "PeekResult",
    "SourceProvider",
    "SourceRef",
    "SourceRegistry",
    "SourceSnapshot",
    "ToolContract",
    "WebDavCalendarSource",
    "Workspace",
    "capture_contracts",
    "check_contracts",
    "default_registry",
]
