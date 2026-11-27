"""WebDAV calendar evidence source (an .ics resource on a CalDAV/WebDAV server).

webdav://host/cal/event.ics uses http, webdavs:// uses https. Peek is PROPFIND Depth 0 for getetag.
Read converts VEVENT blocks to JSON ({"events": [{"uid": ..., "dtstart": ...}]}) so JSON Pointers
such as /events/0/dtstart can be bound like any other source.
"""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, urlunsplit

from .evidence import fingerprint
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
    events, current = [], None
    for line in lines:
        name, sep, value = line.partition(":")
        if not sep:
            continue
        key = name.split(";", 1)[0].lower()
        if key == "begin" and value.upper() == "VEVENT":
            current = {}
        elif key == "end" and value.upper() == "VEVENT" and current is not None:
            events.append(current)
            current = None
        elif current is not None and key not in current:
            current[key] = (value.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
                            .replace("\\;", ";").replace("\\\\", "\\"))
    return {"events": events}


def _etag(value: str | None) -> str | None:
    return "etag:" + value.strip().removeprefix("W/") if value and value.strip() else None


class WebDavCalendarSource:
    schemes: tuple[str, ...] = tuple(SCHEMES)

    def __init__(self, *, headers: dict[str, str] | None = None, timeout: float = 10,
                 ssl_context: ssl.SSLContext | None = None):
        self.headers = dict(headers or {})
        self.timeout = timeout
        self.ssl_context = ssl_context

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
        return urllib.request.urlopen(request, timeout=self.timeout, context=self.ssl_context)

    def peek(self, uri: str) -> PeekResult:
        try:
            with self._open(uri, "PROPFIND", PROPFIND,
                            {"Depth": "0", "Content-Type": "application/xml; charset=utf-8"}) as response:
                tree = ET.fromstring(response.read())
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
        node = tree.find(".//{DAV:}getetag")
        version = _etag(node.text if node is not None else None)
        return PeekResult("ok", version) if version else PeekResult("versionless")

    def _get(self, uri: str) -> tuple[str, bytes]:
        try:
            with self._open(uri, "GET") as response:
                raw = response.read()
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
