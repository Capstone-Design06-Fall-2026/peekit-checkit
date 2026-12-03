"""PeekIt CheckIt. Installable evidence checking for resumable work."""
from pathlib import Path

from .core import (
    GitHubSource,
    HttpSource,
    LocalFileSource,
    PeekResult,
    SourceProvider,
    SourceRegistry,
    SourceSnapshot,
    ToolContract,
    WebDavCalendarSource,
    capture_contracts,
    check_contracts,
    default_registry,
)
from .runtime import Workspace


def plugin_dir() -> Path:
    """Path to the Claude Code plugin included in this installation."""
    return Path(__file__).resolve().parent


__all__ = [
    "GitHubSource",
    "HttpSource",
    "LocalFileSource",
    "PeekResult",
    "SourceProvider",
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
