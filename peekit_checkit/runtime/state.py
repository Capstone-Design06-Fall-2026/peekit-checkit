"""Per-user state for one canonical workspace. Opening a checkout never imports its databases."""

import hashlib
import os
import re
import sqlite3
import time
from pathlib import Path

SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
MARK_TTL = 24 * 60 * 60      # a session mark older than this is left over and no longer counts
MARK_REFRESH = 60 * 60       # an "on" session's mark is rewritten at most this often


def user_state_home() -> Path:
    """The per-user folder that holds PeekIt state, outside any workspace."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        default = Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_STATE_HOME")
        default = Path.home() / ".local" / "state"
    return (Path(base) if base and Path(base).is_absolute() else default) / "peekit"


class SessionMarks:
    """Which Claude Code sessions have PeekIt on, one empty file per session id under <user state>/sessions.

    The MCP server process holds the mode in memory. These marks let a server process that Claude Code starts
    again in the same session (reconnect, plugin reload) pick the mode up instead of starting off."""

    def __init__(self, folder: Path | None = None):
        self.folder = folder or user_state_home() / "sessions"

    def _path(self, session_id: str) -> Path | None:
        return self.folder / session_id if SESSION_ID.fullmatch(session_id or "") else None

    def is_on(self, session_id: str, now: float | None = None) -> bool:
        path = self._path(session_id)
        try:
            return bool(path) and path.is_file() and (now or time.time()) - path.stat().st_mtime < MARK_TTL
        except OSError:
            return False

    def write(self, session_id: str):
        path = self._path(session_id)
        if not path:
            return
        try:
            self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
            path.write_bytes(b"")
            os.utime(path)
        except OSError:
            pass  # The mode in memory still holds; only a restarted server would not pick it up.

    def remove(self, session_id: str):
        path = self._path(session_id)
        try:
            if path:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    def sweep(self, now: float | None = None):
        now = now or time.time()
        try:
            paths = list(self.folder.iterdir())
        except OSError:
            return
        for path in paths:
            try:
                if path.is_file() and now - path.stat().st_mtime >= MARK_TTL:
                    path.unlink(missing_ok=True)
            except OSError:
                pass


class ProjectState:
    def __init__(self, root: Path):
        self.root = root
        identity = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()
        self.folder = user_state_home() / identity

    def check_location(self):
        """State lives outside the workspace. Earlier versions' per-folder "enabled" file is ignored."""
        if (self.folder.parent.is_symlink() or self.folder.is_symlink()
                or self.folder.resolve().is_relative_to(self.root)):
            raise ValueError("피킷 기록은 작업 폴더 밖의 사용자 저장 공간에 보관해 주세요.")

    def connect(self, path: Path, timeout: int) -> sqlite3.Connection:
        self.check_location()
        self.folder.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.folder.mkdir(mode=0o700, exist_ok=True)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("피킷 기록은 일반 파일이어야 합니다.")
        db = sqlite3.connect(path, timeout=timeout)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') LIMIT 1").fetchone():
                raise ValueError("지원하지 않는 피킷 기록 형식입니다.")
            return db
        except BaseException:
            db.close()
            raise
