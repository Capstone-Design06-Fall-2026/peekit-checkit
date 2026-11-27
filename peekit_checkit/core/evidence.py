"""Local file identities and the part of a file on which an action depends."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path


class OutsideWorkspace(ValueError):
    pass


def file_name(root: Path, name: str) -> str:
    path = root / name
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise OutsideWorkspace("작업 폴더 밖의 파일입니다.") from exc
    try:
        resolved = path.resolve().relative_to(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("파일이 작업 폴더 밖을 가리키거나 경로가 바뀌었습니다.") from exc
    if not relative.parts or ".." in relative.parts or ".peekit" in (*relative.parts, *resolved.parts):
        raise OutsideWorkspace("작업 자료 파일을 지정해 주세요.")
    return relative.as_posix()


def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def observed_version(path: Path, content: str | None) -> str | None:
    if content is None or not path.is_file():
        return None
    data = path.read_bytes()
    try:
        disk = data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None
    seen = content.replace("\r\n", "\n")
    return fingerprint(data) if seen == disk or disk == seen + "\n" else None


def changed_files(before: dict, after: dict) -> list[str]:
    return sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))


def file_version(path: Path) -> str | None:
    if not path.exists() and not path.is_symlink():
        return None
    if not path.is_file():
        raise ValueError("일반 파일을 읽을 수 없습니다.")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(131072), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_pointer(pointer: str | None) -> None:
    if pointer is not None and (not isinstance(pointer, str) or
            (pointer and not pointer.startswith("/")) or re.search(r"~(?![01])", pointer)):
        raise ValueError("필드는 JSON Pointer로 지정해 주세요.")


@dataclass(frozen=True)
class FileRef:
    """Whole-file dependency, or a JSON Pointer whose scalar value is copied or checked."""
    path: str
    pointer: str | None = None
    use: str = "value"

    def __post_init__(self):
        if not isinstance(self.path, str) or not self.path:
            raise ValueError("근거 파일 경로가 필요합니다.")
        if self.use not in ("value", "condition"):
            raise ValueError("근거 용도는 value 또는 condition입니다.")
        validate_pointer(self.pointer)


def selected_value(data: bytes, pointer: str):
    value = locate(json.loads(data), pointer)
    if isinstance(value, (dict, list)):
        raise ValueError("근거로 사용할 개별 값을 지정해 주세요.")
    return value


def locate(value, pointer: str):
    """Follow a JSON Pointer through decoded JSON. The empty pointer is the whole document."""
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
            index = int(key)
            if index < len(value):
                value = value[index]
                continue
        elif isinstance(value, dict) and key in value:
            value = value[key]
            continue
        raise ValueError(f"필드를 찾을 수 없습니다: {pointer}")
    return value


def value_hash(value) -> str:
    return fingerprint(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))
