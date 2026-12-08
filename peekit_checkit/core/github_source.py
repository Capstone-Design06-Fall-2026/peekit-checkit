"""GitHub evidence source through the authenticated `gh` CLI.

A URI names a REST API path: github://repos/OWNER/REPO/issues/12 reads `gh api repos/OWNER/REPO/issues/12`.
Peek is a HEAD request whose ETag is the version, so an unchanged issue or file costs no body transfer.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable

from .evidence import fingerprint
from .sources import PeekResult, SourceSnapshot

PREFIX = "github://"
PATH_RE = re.compile(r"[A-Za-z0-9._~/%=&?,+-]+")
Runner = Callable[[list[str]], tuple[int, bytes]]
TIMEOUT = 30  # seconds


def run_gh(args: list[str]) -> tuple[int, bytes]:
    gh = shutil.which("gh")
    if gh is None:
        raise ValueError("GitHub 근거를 확인하려면 gh CLI가 필요합니다.")
    try:
        done = subprocess.run([gh, *args], capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"gh CLI가 {TIMEOUT}초 안에 끝나지 않았습니다.") from exc
    if done.returncode != 0 and not done.stdout.lstrip().startswith(b"HTTP/"):
        detail = (done.stderr or done.stdout).decode("utf-8", "replace").strip()
        raise ValueError(f"gh CLI 실행에 실패했습니다: {detail}" if detail
                         else f"gh CLI 실행에 실패했습니다 (exit {done.returncode})")
    return done.returncode, done.stdout


def parse_response(raw: bytes) -> tuple[int, dict[str, str], bytes]:
    """Split `gh api -i` output into status code, lower-cased headers and body."""
    normalized = raw.replace(b"\r\n", b"\n")
    while True:
        head, _, body = normalized.partition(b"\n\n")
        lines = head.decode("latin-1").split("\n")
        match = re.match(r"HTTP/\S+\s+(\d{3})", lines[0])
        if not match:
            raise ValueError("gh 응답을 해석할 수 없습니다.")
        status = int(match.group(1))
        if 300 <= status < 400 and body.startswith(b"HTTP/"):
            normalized = body
            continue
        headers = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if sep:
                headers[name.strip().lower()] = value.strip()
        return status, headers, body


def _version(headers: dict[str, str]) -> str | None:
    etag = headers.get("etag")
    return "etag:" + etag.removeprefix("W/") if etag else None


class GitHubSource:
    schemes: tuple[str, ...] = ("github",)

    def __init__(self, runner: Runner = run_gh):
        self.runner = runner

    def normalize(self, uri: str) -> str:
        if not uri.lower().startswith(PREFIX):
            raise ValueError(f"github:// 주소가 필요합니다: {uri}")
        path = uri[len(PREFIX):].strip("/")
        if not path or not PATH_RE.fullmatch(path) or ".." in path.split("/"):
            raise ValueError(f"GitHub API 경로를 확인해 주세요: {uri}")
        return PREFIX + path

    def _call(self, uri: str, method: str) -> tuple[int, dict[str, str], bytes]:
        path = self.normalize(uri)[len(PREFIX):]
        code, raw = self.runner(["api", "-i", "--method", method, path])
        if code != 0 and not raw.lstrip().startswith(b"HTTP/"):
            detail = raw.decode("utf-8", "replace").strip()
            raise ValueError(f"gh CLI 실행에 실패했습니다: {detail}" if detail
                             else f"gh CLI 실행에 실패했습니다 (exit {code})")
        return parse_response(raw)

    def peek(self, uri: str) -> PeekResult:
        status, headers, _ = self._call(uri, "HEAD")
        if status in (404, 410):
            return PeekResult("missing")
        if status in (405, 501):
            return PeekResult("versionless")
        if status >= 400:
            raise ValueError(f"GitHub 근거를 확인할 수 없습니다: {uri} (HTTP {status})")
        version = _version(headers)
        return PeekResult("ok", version) if version else PeekResult("versionless")

    def read(self, uri: str) -> SourceSnapshot:
        name = self.normalize(uri)
        status, headers, body = self._call(name, "GET")
        if status >= 400:
            raise ValueError(f"GitHub 근거를 읽을 수 없습니다: {name} (HTTP {status})")
        return SourceSnapshot(uri=name, version=_version(headers) or fingerprint(body), data=body,
                              content_type=headers.get("content-type", "application/json"))

    def observe(self, uri: str, content: str | None) -> str | None:
        if content is None:
            return None
        snap = self.read(uri)
        return snap.version if snap.data.decode("utf-8", "replace").strip() == content.strip() else None
