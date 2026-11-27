"""PeekIt CheckIt. Installable evidence checking for resumable work."""
from pathlib import Path

from .core import (
    FileRef,
    LocalFileSource,
    PeekResult,
    SourceProvider,
    SourceRef,
    SourceRegistry,
    SourceSnapshot,
    ToolContract,
    Workspace,
)


def plugin_dir() -> Path:
    """Path to the Claude Code plugin included in this installation."""
    return Path(__file__).resolve().parent


__all__ = [
    "FileRef",
    "LocalFileSource",
    "PeekResult",
    "SourceProvider",
    "SourceRef",
    "SourceRegistry",
    "SourceSnapshot",
    "ToolContract",
    "Workspace",
    "plugin_dir",
]
