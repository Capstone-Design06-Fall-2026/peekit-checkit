"""HTTP(S) evidence source. Peek is a HEAD request; ETag or Last-Modified is the version."""
from __future__ import annotations

import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from urllib.parse import urlsplit, urlunsplit

from .evidence import fingerprint
from .sources import PeekResult, SourceSnapshot


DEFAULT_MAX_BYTES = 10 * 1024 * 1024


def _header_versions(headers) -> tuple[str, ...]:
    versions: list[str] = []
    etag = headers.get("ETag")
    if etag:
        # Servers often weaken a strong ETag when they compress the GET body.
        versions.append("etag:" + etag.removeprefix("W/"))
    modified = headers.get("Last-Modified")
    if modified:
        versions.append("last-modified:" + modified)
    return tuple(versions)


def _header_version(headers) -> str | None:
    versions = _header_versions(headers)
    return versions[0] if versions else None


def _read_limited(response, max_bytes: int, uri: str) -> bytes:
    data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"근거 응답 크기가 제한({max_bytes}바이트)을 넘었습니다: {uri}")
    return data


def authorize(request: urllib.request.Request, lookup: Callable[[str], dict[str, str]] | None) -> None:
    """Attach the headers configured for the request host. They go only over HTTPS and never follow a redirect."""
    if lookup is None:
        return
    parts = urlsplit(request.full_url)
    headers = lookup(parts.hostname)
    if headers and parts.scheme != "https":
        raise ValueError(f"인증 헤더는 HTTPS 주소에만 보냅니다: {parts.hostname}")
    for name, value in headers.items():
        request.add_unredirected_header(name, value)


class HttpSource:
    schemes: tuple[str, ...] = ("http", "https")

    def __init__(self, *, headers: dict[str, str] | None = None, timeout: float = 10,
                 ssl_context: ssl.SSLContext | None = None, max_bytes: int = DEFAULT_MAX_BYTES,
                 host_headers: Callable[[str], dict[str, str]] | None = None):
        if type(max_bytes) is not int or max_bytes < 1:
            raise ValueError("최대 응답 크기(max_bytes)는 양의 정수여야 합니다.")
        self.headers = dict(headers or {})
        self.timeout = timeout
        self.ssl_context = ssl_context
        self.max_bytes = max_bytes
        self.host_headers = host_headers

    def normalize(self, uri: str) -> str:
        parts = urlsplit(uri)
        if parts.scheme.lower() not in self.schemes or not parts.hostname:
            raise ValueError(f"HTTP(S) 주소가 필요합니다: {uri}")
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))

    def _open(self, uri: str, method: str):
        request = urllib.request.Request(self.normalize(uri), method=method, headers=self.headers)
        authorize(request, self.host_headers)
        return urllib.request.urlopen(request, timeout=self.timeout, context=self.ssl_context)

    def peek(self, uri: str) -> PeekResult:
        try:
            with self._open(uri, "HEAD") as response:
                version = _header_version(response.headers)
        except urllib.error.HTTPError as err:
            if err.code in (404, 410):
                return PeekResult("missing")
            if err.code in (405, 501):  # No HEAD support: the caller must read the body.
                return PeekResult("versionless")
            raise ValueError(f"근거를 확인할 수 없습니다: {uri} (HTTP {err.code})") from err
        except urllib.error.URLError as err:
            raise ValueError(f"근거에 연결할 수 없습니다: {uri} ({err.reason})") from err
        return PeekResult("ok", version) if version else PeekResult("versionless")

    def read(self, uri: str) -> SourceSnapshot:
        name = self.normalize(uri)
        try:
            with self._open(name, "GET") as response:
                data = _read_limited(response, self.max_bytes, name)
                versions = _header_versions(response.headers)
                version = versions[0] if versions else fingerprint(data)
                content_type = response.headers.get("Content-Type", "application/octet-stream")
                metadata = {"versions": versions} if versions else {}
        except urllib.error.HTTPError as err:
            raise ValueError(f"근거를 읽을 수 없습니다: {name} (HTTP {err.code})") from err
        except urllib.error.URLError as err:
            raise ValueError(f"근거에 연결할 수 없습니다: {name} ({err.reason})") from err
        return SourceSnapshot(uri=name, version=version, data=data, content_type=content_type, metadata=metadata)

    def observe(self, uri: str, content: str | None) -> str | None:
        if content is None:
            return None
        snap = self.read(uri)
        try:
            body = snap.data.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return None
        seen = content.replace("\r\n", "\n")
        return snap.version if seen in (body, body.removesuffix("\n")) else None
