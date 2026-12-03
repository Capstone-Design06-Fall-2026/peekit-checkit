"""HttpSource against a local HTTP server: HEAD versions, missing pages and Workspace verdicts."""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fake_llm import FakeLLM, spec, value, watch
from peekit_checkit import HttpSource, LocalFileSource, SourceRegistry, Workspace

REQUEST = "공고의 마감일을 초안에 적어 줘."


class Site:
    def __init__(self):
        self.pages: dict[str, tuple[bytes, str | None]] = {}
        self.last_modified: dict[str, str] = {}
        self.head_omits_etag = False
        self.methods: list[str] = []
        self.head_allowed = True


def handler(site: Site):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body: bool):
            site.methods.append(self.command)
            page = site.pages.get(self.path)
            if page is None:
                self.send_error(404)
                return
            data, etag = page
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if etag and (body or not site.head_omits_etag):
                self.send_header("ETag", etag)
            if self.path in site.last_modified:
                self.send_header("Last-Modified", site.last_modified[self.path])
            self.end_headers()
            if body:
                self.wfile.write(data)

        def do_GET(self):
            self._send(True)

        def do_HEAD(self):
            if not site.head_allowed:
                site.methods.append("HEAD")
                self.send_error(405)
                return
            self._send(False)
    return Handler


class HttpSourceTests(unittest.TestCase):
    def setUp(self):
        self.site = Site()
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.site))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        self.source = HttpSource(timeout=5)

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        state = str(Path(temp.name) / "state")
        sandbox = patch.dict(os.environ, {"XDG_STATE_HOME": state, "LOCALAPPDATA": state})
        sandbox.start()
        self.addCleanup(sandbox.stop)

    def put(self, path, payload, etag='"v1"'):
        self.site.pages[path] = (json.dumps(payload, ensure_ascii=False).encode("utf-8"), etag)

    def test_normalize_peek_read(self):
        self.assertEqual(self.source.normalize("HTTP://Example.COM"), "http://example.com/")
        with self.assertRaises(ValueError):
            self.source.normalize("ftp://example.com/a")
        self.put("/posting", {"status": "모집 중"})
        url = self.base + "/posting"
        self.assertEqual(self.source.peek(url).version, 'etag:"v1"')
        snap = self.source.read(url)
        self.assertEqual((snap.version, json.loads(snap.data)), ('etag:"v1"', {"status": "모집 중"}))
        self.assertEqual(self.source.observe(url, snap.data.decode("utf-8")), 'etag:"v1"')
        self.assertIsNone(self.source.observe(url, "다른 내용"))
        self.assertEqual(self.source.peek(self.base + "/nope").status, "missing")
        with self.assertRaises(ValueError):
            self.source.read(self.base + "/nope")

    def test_no_etag_or_head_is_versionless(self):
        self.put("/feed", {"limit": 3}, etag=None)
        self.assertEqual(self.source.peek(self.base + "/feed").status, "versionless")
        self.site.head_allowed = False
        self.put("/feed", {"limit": 3})
        self.assertEqual(self.source.peek(self.base + "/feed").status, "versionless")

    def test_workspace_verdicts_over_http(self):
        url = self.base + "/posting"
        self.put(url[len(self.base):], {"deadline": "2026-12-01", "q2_max_len": 1000})
        work = Workspace(self.root, registry=SourceRegistry([self.source], default=LocalFileSource(self.root)))
        (self.root / "draft.md").write_text("초안\n", encoding="utf-8")
        work.observe("s", "draft.md", "초안\n")
        work.observe_source("s", url)
        rules = spec(bindings=[value("deadline", url, "/deadline")], watches=[watch(url, "/q2_max_len", "글자 수 제한")])
        work.save_plan(FakeLLM(rules), session="s", target="draft.md", action="지원서 수정", sources=[url],
                       request=REQUEST, values={"deadline": "2026-12-01"})
        self.site.methods.clear()
        self.assertEqual(work.resume()[0]["verdict"], "KEEP")
        self.assertEqual(self.site.methods, ["HEAD"])

        self.put("/posting", {"deadline": "2026-12-10", "q2_max_len": 1000}, etag='"v2"')
        self.assertEqual(work.resume()[0]["verdict"], "REFRESH")
        self.put("/posting", {"deadline": "2026-12-10", "q2_max_len": 700}, etag='"v3"')
        self.assertEqual(work.resume()[0]["verdict"], "REPLAN")
        del self.site.pages["/posting"]
        self.assertEqual(work.resume()[0]["verdict"], "BLOCK")

    def test_max_bytes_and_head_get_validator_mismatch(self):
        with self.assertRaises(ValueError):
            HttpSource(max_bytes=0)
        small = HttpSource(timeout=5, max_bytes=10)
        self.put("/big", {"text": "0123456789abcdef"})
        with self.assertRaisesRegex(ValueError, "크기가 제한"):
            small.read(self.base + "/big")

        # HEAD returns only Last-Modified while GET returns both ETag and Last-Modified
        url = self.base + "/mixed"
        self.site.head_omits_etag = True
        self.site.last_modified["/mixed"] = "Fri, 04 Dec 2026 00:00:00 GMT"
        self.put("/mixed", {"deadline": "2026-12-01"}, etag='"v1"')
        work = Workspace(self.root, registry=SourceRegistry([self.source], default=LocalFileSource(self.root)))
        (self.root / "draft.md").write_text("초안\n", encoding="utf-8")
        work.observe("s", "draft.md", "초안\n")
        work.observe_source("s", url)
        work.save_plan(FakeLLM(spec(bindings=[value("deadline", url, "/deadline")])), session="s", target="draft.md",
                       action="지원서 수정", sources=[url], request=REQUEST, values={"deadline": "2026-12-01"})

        self.assertEqual(work.resume()[0]["verdict"], "KEEP")

        self.site.last_modified["/mixed"] = "Fri, 04 Dec 2026 01:00:00 GMT"
        self.put("/mixed", {"deadline": "2026-12-10"}, etag='"v2"')
        res, = work.resume()
        self.assertEqual((res["verdict"], res["changes"][0]["value"]), ("REFRESH", {"deadline": "2026-12-10"}))


if __name__ == "__main__":
    unittest.main()
