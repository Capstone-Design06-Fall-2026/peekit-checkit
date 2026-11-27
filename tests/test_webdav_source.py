"""WebDavCalendarSource against a local server answering PROPFIND and GET for an .ics event."""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from peekit_checkit import LocalFileSource, SourceRef, SourceRegistry, Workspace
from peekit_checkit.core.webdav_source import WebDavCalendarSource, parse_ics

EVENT = """BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:interview-1\r
SUMMARY:면접\\, 1차\r
DTSTART;TZID=Asia/Seoul:20261203T140000\r
DESCRIPTION:긴 설명이\r
  이어집니다\r
END:VEVENT\r
END:VCALENDAR\r
"""


class Calendar:
    def __init__(self):
        self.files: dict[str, tuple[str, str]] = {}
        self.methods: list[str] = []


def handler(cal: Calendar):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_PROPFIND(self):
            self.methods_append()
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            entry = cal.files.get(self.path)
            if entry is None or self.headers.get("Depth") != "0":
                self.send_error(404)
                return
            body = (f'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"><d:response><d:href>{self.path}</d:href>'
                    f'<d:propstat><d:prop><d:getetag>{entry[1]}</d:getetag></d:prop>'
                    f'<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>').encode()
            self.send_response(207)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.methods_append()
            entry = cal.files.get(self.path)
            if entry is None:
                self.send_error(404)
                return
            data = entry[0].encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar")
            self.send_header("ETag", entry[1])
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def methods_append(self):
            cal.methods.append(self.command)
    return Handler


class WebDavSourceTests(unittest.TestCase):
    def setUp(self):
        self.cal = Calendar()
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.cal))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.uri = f"webdav://127.0.0.1:{server.server_address[1]}/cal/interview.ics"
        self.source = WebDavCalendarSource(timeout=5)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        state = str(Path(temp.name) / "state")
        sandbox = patch.dict(os.environ, {"XDG_STATE_HOME": state, "LOCALAPPDATA": state})
        sandbox.start()
        self.addCleanup(sandbox.stop)

    def test_parse_ics(self):
        event, = parse_ics(EVENT)["events"]
        self.assertEqual(event["uid"], "interview-1")
        self.assertEqual(event["summary"], "면접, 1차")
        self.assertEqual(event["dtstart"], "20261203T140000")
        self.assertEqual(event["description"], "긴 설명이 이어집니다")

    def test_peek_read_and_workspace(self):
        with self.assertRaises(ValueError):
            self.source.normalize("http://127.0.0.1/cal.ics")
        self.assertEqual(self.source.peek(self.uri).status, "missing")
        self.cal.files["/cal/interview.ics"] = (EVENT, '"e1"')
        self.assertEqual(self.source.peek(self.uri).version, 'etag:"e1"')
        snap = self.source.read(self.uri)
        self.assertEqual(snap.version, 'etag:"e1"')
        self.assertEqual(json.loads(snap.data)["events"][0]["uid"], "interview-1")
        self.assertEqual(self.source.observe(self.uri, EVENT), 'etag:"e1"')

        work = Workspace(self.root, registry=SourceRegistry([self.source], default=LocalFileSource(self.root)))
        (self.root / "plan.md").write_text("면접 준비\n", encoding="utf-8")
        work.observe("s", "plan.md", "면접 준비\n")
        work.observe_source("s", self.uri)
        work.checkpoint("s", "plan.md", "면접 일정 반영", [SourceRef(self.uri, "/events/0/dtstart")])
        self.cal.methods.clear()
        self.assertEqual(work.resume()[0]["verdict"], "KEEP")
        self.assertEqual(self.cal.methods, ["PROPFIND"])
        self.cal.files["/cal/interview.ics"] = (EVENT.replace("20261203T140000", "20261204T100000"), '"e2"')
        result, = work.resume()
        self.assertEqual((result["verdict"], result["changes"][0]["value"]), ("REFRESH", "20261204T100000"))


if __name__ == "__main__":
    unittest.main()
