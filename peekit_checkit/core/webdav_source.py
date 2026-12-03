"""WebDAV calendar evidence source (an .ics resource on a CalDAV/WebDAV server).

webdav://host/cal/event.ics uses http, webdavs:// uses https. Peek is PROPFIND Depth 0 for getetag.
Read converts VEVENT blocks to JSON ({"events": [{"uid": ..., "dtstart": ...}]}) so JSON Pointers
such as /events/0/dtstart can be bound like any other source.
"""
from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from urllib.parse import urlsplit, urlunsplit

from .evidence import fingerprint
from .http_source import DEFAULT_MAX_BYTES, _read_limited, authorize
from .sources import PeekResult, SourceSnapshot

SCHEMES = {"webdav": "http", "webdavs": "https"}
PROPFIND = (b'<?xml version="1.0" encoding="utf-8"?>'
            b'<d:propfind xmlns:d="DAV:"><d:prop><d:getetag/></d:prop></d:propfind>')


def parse_ics(text: str) -> dict:
    """Unfold iCalendar lines and collect each VEVENT's properties (parameters dropped, names lower-cased)."""
    lines: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        elif line:
            lines.append(line)
    events, current, subdepth = [], None, 0
    for line in lines:
        name, sep, value = line.partition(":")
        if not sep:
            continue
        key = name.split(";", 1)[0].lower()
        upper = value.upper()
        if key == "begin":
            if current is None and upper == "VEVENT":
                current = {}
            elif current is not None:
                subdepth += 1
        elif key == "end" and current is not None:
            if subdepth > 0:
                subdepth -= 1
            elif upper == "VEVENT":
                events.append(current)
                current = None
        elif current is not None and subdepth == 0 and key not in current:
            current[key] = (value.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
                            .replace("\\;", ";").replace("\\\\", "\\"))
    return {"events": events}


def _etag(value: str | None) -> str | None:
    return "etag:" + value.strip().removeprefix("W/") if value and value.strip() else None


def _propfind_etag(tree: ET.Element) -> str | None:
    propstats = tree.findall(".//{DAV:}propstat")
    if not propstats:
        node = tree.find(".//{DAV:}getetag")
        return _etag(node.text if node is not None else None)
    for propstat in propstats:
        status = propstat.findtext("{DAV:}status") or ""
        if status and not re.search(r"\b200\b", status):
            continue
        node = propstat.find(".//{DAV:}getetag")
        etag = _etag(node.text if node is not None else None)
        if etag:
            return etag
    return None


class WebDavCalendarSource:
    schemes: tuple[str, ...] = tuple(SCHEMES)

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
        if parts.scheme.lower() not in SCHEMES or not parts.hostname:
            raise ValueError(f"webdav:// 또는 webdavs:// 주소가 필요합니다: {uri}")
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))

    def _url(self, uri: str) -> str:
        parts = urlsplit(self.normalize(uri))
        return urlunsplit((SCHEMES[parts.scheme], parts.netloc, parts.path, parts.query, ""))

    def _open(self, uri: str, method: str, body: bytes | None = None, headers: dict[str, str] | None = None):
        request = urllib.request.Request(self._url(uri), data=body, method=method,
                                         headers={**self.headers, **(headers or {})})
        authorize(request, self.host_headers)
        return urllib.request.urlopen(request, timeout=self.timeout, context=self.ssl_context)

    def peek(self, uri: str) -> PeekResult:
        try:
            with self._open(uri, "PROPFIND", PROPFIND,
                            {"Depth": "0", "Content-Type": "application/xml; charset=utf-8"}) as response:
                tree = ET.fromstring(_read_limited(response, self.max_bytes, uri))
        except urllib.error.HTTPError as err:
            if err.code in (404, 410):
                return PeekResult("missing")
            if err.code in (405, 501):
                return PeekResult("versionless")
            raise ValueError(f"캘린더 근거를 확인할 수 없습니다: {uri} (HTTP {err.code})") from err
        except urllib.error.URLError as err:
            raise ValueError(f"캘린더에 연결할 수 없습니다: {uri} ({err.reason})") from err
        except ET.ParseError as err:
            raise ValueError(f"캘린더 응답을 해석할 수 없습니다: {uri}") from err
        version = _propfind_etag(tree)
        return PeekResult("ok", version) if version else PeekResult("versionless")

    def _get(self, uri: str) -> tuple[str, bytes]:
        try:
            with self._open(uri, "GET") as response:
                raw = _read_limited(response, self.max_bytes, uri)
                return _etag(response.headers.get("ETag")) or fingerprint(raw), raw
        except urllib.error.HTTPError as err:
            raise ValueError(f"캘린더 근거를 읽을 수 없습니다: {uri} (HTTP {err.code})") from err
        except urllib.error.URLError as err:
            raise ValueError(f"캘린더에 연결할 수 없습니다: {uri} ({err.reason})") from err

    def read(self, uri: str) -> SourceSnapshot:
        name = self.normalize(uri)
        version, raw = self._get(name)
        try:
            calendar = parse_ics(raw.decode("utf-8-sig"))
        except UnicodeDecodeError as err:
            raise ValueError(f"캘린더를 UTF-8로 읽을 수 없습니다: {name}") from err
        data = json.dumps(calendar, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return SourceSnapshot(uri=name, version=version, data=data, content_type="application/json",
                              metadata={"format": "text/calendar"})

    def observe(self, uri: str, content: str | None) -> str | None:
        if content is None:
            return None
        version, raw = self._get(self.normalize(uri))
        try:
            body = raw.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return None
        return version if content.replace("\r\n", "\n").strip() == body.strip() else None
