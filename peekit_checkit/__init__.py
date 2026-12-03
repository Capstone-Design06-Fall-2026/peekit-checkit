"""PeekIt CheckIt. Installable evidence checking for resumable work."""
from pathlib import Path

from .core import (
    FileRef,
    GitHubSource,
    HttpSource,
    LocalFileSource,
    PeekResult,
    SourceProvider,
    SourceRef,
    SourceRegistry,
    SourceSnapshot,
    ToolContract,
    WebDavCalendarSource,
    Workspace,
    capture_contracts,
    check_contracts,
    default_registry,
)


def plugin_dir() -> Path:
    """Path to the Claude Code plugin included in this installation."""
    return Path(__file__).resolve().parent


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
    "plugin_dir",
]
