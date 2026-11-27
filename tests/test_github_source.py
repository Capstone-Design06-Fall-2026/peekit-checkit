"""GitHubSource with a fake `gh api -i` runner: ETag peeks, missing issues and parsing."""

import json
import unittest

from peekit_checkit.core.github_source import GitHubSource, parse_response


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


if __name__ == "__main__":
    unittest.main()
