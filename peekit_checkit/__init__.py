"""PeekIt CheckIt. Installable local evidence checking for resumable work."""
from pathlib import Path

from .core import FileRef, Workspace


def plugin_dir() -> Path:
    """Path to the Claude Code plugin included in this installation."""
    return Path(__file__).resolve().parent


__all__ = ["FileRef", "Workspace", "plugin_dir"]
