"""GitHubSource with a fake `gh api -i` runner: ETag peeks, missing issues and parsing."""

import json
import subprocess
import unittest
from unittest.mock import patch

from peekit_checkit import GitHubSource
from peekit_checkit.core.github_source import parse_response, run_gh


class FakeGh:
    def __init__(self):
        self.pages: dict[str, tuple[dict, str]] = {}
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(args)
        method, path = args[3], args[4]
        page = self.pages.get(path)
        if page is None:
            return 1, b'HTTP/2.0 404 Not Found\r\nContent-Type: application/json\r\n\r\n{"message":"Not Found"}'
        payload, etag = page
        if method == "GET":
            etag = "W/" + etag
        body = b"" if method == "HEAD" else json.dumps(payload).encode()
        return 0, f"HTTP/2.0 200 OK\r\nEtag: {etag}\r\nContent-Type: application/json\r\n\r\n".encode() + body


class GitHubSourceTests(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGh()
        self.source = GitHubSource(self.gh)

    def test_normalize(self):
        self.assertEqual(self.source.normalize("github://repos/o/r/issues/1/"), "github://repos/o/r/issues/1")
        for bad in ("https://api.github.com/x", "github://", "github://repos/../x", "github://a b"):
            with self.assertRaises(ValueError):
                self.source.normalize(bad)

    def test_peek_and_read_share_strong_etag(self):
        self.gh.pages["repos/o/r/issues/1"] = ({"state": "open"}, '"abc"')
        uri = "github://repos/o/r/issues/1"
        self.assertEqual(self.source.peek(uri).version, 'etag:"abc"')
        snap = self.source.read(uri)
        self.assertEqual((snap.version, json.loads(snap.data)), ('etag:"abc"', {"state": "open"}))
        self.assertEqual(self.gh.calls[0], ["api", "-i", "--method", "HEAD", "repos/o/r/issues/1"])
        self.assertEqual(self.source.observe(uri, snap.data.decode()), 'etag:"abc"')

    def test_missing_and_errors(self):
        self.assertEqual(self.source.peek("github://repos/o/r/issues/9").status, "missing")
        with self.assertRaises(ValueError):
            self.source.read("github://repos/o/r/issues/9")
        with self.assertRaises(ValueError):
            parse_response(b"not http")
        status, headers, body = parse_response(b"HTTP/1.1 200 OK\nETag: x\n\n{}")
        self.assertEqual((status, headers["etag"], body), (200, "x", b"{}"))

    def test_cli_failure_preserves_error_and_redirects_parse(self):
        broken = GitHubSource(lambda args: (1, b"not logged into any GitHub hosts"))
        with self.assertRaisesRegex(ValueError, "not logged into any GitHub hosts"):
            broken.peek("github://repos/o/r/issues/1")

        fake_done = subprocess.CompletedProcess(["gh"], 1, stdout=b"", stderr=b"token expired\n")
        with patch("peekit_checkit.core.github_source.shutil.which", return_value="gh"), \
             patch("peekit_checkit.core.github_source.subprocess.run", return_value=fake_done):
            with self.assertRaisesRegex(ValueError, "token expired"):
                run_gh(["api", "-i", "repos/o/r/issues/1"])

        slow = subprocess.TimeoutExpired(["gh"], 30)
        with patch("peekit_checkit.core.github_source.shutil.which", return_value="gh"), \
             patch("peekit_checkit.core.github_source.subprocess.run", side_effect=slow):
            with self.assertRaisesRegex(ValueError, "30초 안에 끝나지 않았습니다"):
                run_gh(["api", "-i", "repos/o/r/issues/1"])

        redirected = (b"HTTP/2.0 301 Moved Permanently\r\nLocation: /new\r\n\r\n"
                      b"HTTP/2.0 200 OK\r\nETag: \"v2\"\r\n\r\n{\"ok\":true}")
        status, headers, body = parse_response(redirected)
        self.assertEqual((status, headers["etag"], body), (200, '"v2"', b'{"ok":true}'))

        no_head = GitHubSource(lambda args: (1, b"HTTP/2.0 405 Method Not Allowed\r\n\r\n"))
        self.assertEqual(no_head.peek("github://repos/o/r/issues/1").status, "versionless")


if __name__ == "__main__":
    unittest.main()
