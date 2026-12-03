"""Per-user state for one canonical workspace. Opening a checkout never imports its databases."""

import hashlib
import os
import sqlite3
from pathlib import Path


def user_state_home() -> Path:
    """The per-user folder that holds PeekIt state, outside any workspace."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        default = Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_STATE_HOME")
        default = Path.home() / ".local" / "state"
    return (Path(base) if base and Path(base).is_absolute() else default) / "peekit"


class ProjectState:
    def __init__(self, root: Path):
        self.root = root
        identity = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()
        self.folder = user_state_home() / identity
        self.consent = self.folder / "enabled"

    def _check_location(self):
        if (self.folder.parent.is_symlink() or self.folder.is_symlink()
                or self.folder.resolve().is_relative_to(self.root)):
            raise ValueError("피킷 기록은 작업 폴더 밖의 사용자 저장 공간에 보관해 주세요.")

    def enabled(self) -> bool:
        try:
            self._check_location()
            return not self.consent.is_symlink() and self.consent.is_file()
        except (OSError, RuntimeError, ValueError):
            return False

    def set_consent(self, on: bool):
        self._check_location()
        if not on:
            self.consent.unlink(missing_ok=True)
        elif not self.enabled():
            # Create exclusively: do not follow a link or overwrite an existing file.
            with self.consent.open("xb"):
                pass

    def connect(self, path: Path, timeout: int) -> sqlite3.Connection:
        self._check_location()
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
