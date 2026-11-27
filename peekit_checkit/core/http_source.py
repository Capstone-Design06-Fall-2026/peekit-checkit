"""HTTP(S) evidence source. Peek is a HEAD request; ETag or Last-Modified is the version."""
from __future__ import annotations

import ssl
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit

from .evidence import fingerprint
from .sources import PeekResult, SourceSnapshot


def _header_version(headers) -> str | None:
    etag = headers.get("ETag")
    if etag:
        # Servers often weaken a strong ETag when they compress the GET body.
        return "etag:" + etag.removeprefix("W/")
    modified = headers.get("Last-Modified")
    return "last-modified:" + modified if modified else None


class HttpSource:
    schemes: tuple[str, ...] = ("http", "https")

    def __init__(self, *, headers: dict[str, str] | None = None, timeout: float = 10,
                 ssl_context: ssl.SSLContext | None = None):
        self.headers = dict(headers or {})
        self.timeout = timeout
        self.ssl_context = ssl_context

    def normalize(self, uri: str) -> str:
        parts = urlsplit(uri)
        if parts.scheme.lower() not in self.schemes or not parts.hostname:
            raise ValueError(f"HTTP(S) 주소가 필요합니다: {uri}")
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))

    def _open(self, uri: str, method: str):
        request = urllib.request.Request(self.normalize(uri), method=method, headers=self.headers)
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
                data = response.read()
                version = _header_version(response.headers) or fingerprint(data)
                content_type = response.headers.get("Content-Type", "application/octet-stream")
        except urllib.error.HTTPError as err:
            raise ValueError(f"근거를 읽을 수 없습니다: {name} (HTTP {err.code})") from err
        except urllib.error.URLError as err:
            raise ValueError(f"근거에 연결할 수 없습니다: {name} ({err.reason})") from err
        return SourceSnapshot(uri=name, version=version, data=data, content_type=content_type)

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
