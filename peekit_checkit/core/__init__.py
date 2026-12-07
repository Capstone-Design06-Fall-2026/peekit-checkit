"""The pure core: preprocessing (the internal model) -> rules -> dependencies -> Peek -> Check -> verdict.

Nothing here knows about MCP, hooks or storage. Real use (peekit_checkit.runtime) and the benchmark both
call preprocess() with the same kind of input and check() before the plan runs.
"""
from collections.abc import Sequence
from pathlib import Path

from .contracts import ToolContract, capture as capture_contracts, check as check_contracts
from .engine import check, describe, register
from .github_source import GitHubSource
from .http_source import HttpSource
from .llm import LLMError, StructuredLLM
from .preprocess import PlanInput, Preprocessed, preprocess
from .sources import LocalFileSource, PeekResult, SourceProvider, SourceRegistry, SourceSnapshot
from .webdav_source import WebDavCalendarSource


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
    "GitHubSource",
    "HttpSource",
    "LLMError",
    "LocalFileSource",
    "PeekResult",
    "PlanInput",
    "Preprocessed",
    "SourceProvider",
    "SourceRegistry",
    "SourceSnapshot",
    "StructuredLLM",
    "ToolContract",
    "WebDavCalendarSource",
    "capture_contracts",
    "check",
    "check_contracts",
    "default_registry",
    "describe",
    "preprocess",
    "register",
]
