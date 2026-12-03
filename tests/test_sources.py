"""Tests for the SourceProvider abstraction, SourceRegistry, and Workspace integration."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peekit_checkit import (
    FileRef,
    GitHubSource,
    HttpSource,
    LocalFileSource,
    PeekResult,
    SourceProvider,
    SourceRef,
    SourceRegistry,
    SourceSnapshot,
    ToolContract,
    WebDavCalendarSource,
    Workspace,
    capture_contracts,
    check_contracts,
    default_registry,
)
from peekit_checkit.core.evidence import OutsideWorkspace, fingerprint


class MemorySource:
    """Minimal in-memory SourceProvider used to verify Peek-before-Read semantics."""
    schemes = ("mem",)

    def __init__(self):
        self.items: dict[str, tuple[str | None, bytes]] = {}
        self.peek_calls: list[str] = []
        self.read_calls: list[str] = []

    def put(self, uri: str, payload: dict | bytes, version: str | None = "v1") -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.items[self.normalize(uri)] = (version, data)

    def delete(self, uri: str) -> None:
        self.items.pop(self.normalize(uri), None)

    def normalize(self, uri: str) -> str:
        if not uri.startswith("mem://"):
            raise ValueError("mem:// URI가 필요합니다.")
        return uri.rstrip("/")

    def peek(self, uri: str) -> PeekResult:
        key = self.normalize(uri)
        self.peek_calls.append(key)
        entry = self.items.get(key)
        if entry is None:
            return PeekResult("missing")
        version, _ = entry
        if version is None:
            return PeekResult("versionless")
        return PeekResult("ok", version)

    def read(self, uri: str) -> SourceSnapshot:
        key = self.normalize(uri)
        self.read_calls.append(key)
        entry = self.items.get(key)
        if entry is None:
            raise ValueError(f"근거를 읽을 수 없습니다: {key}")
        version, data = entry
        return SourceSnapshot(uri=key, version=version or fingerprint(data), data=data, content_type="application/json")

    def observe(self, uri: str, content: str | None) -> str | None:
        if content is None:
            return None
        snap = self.read(uri)
        return snap.version if snap.data.decode("utf-8") == content else None


class SourceInterfaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        state_home = str(Path(temp.name) / "user-state")
        sandbox = patch.dict(os.environ, {"XDG_STATE_HOME": state_home, "LOCALAPPDATA": state_home})
        sandbox.start()
        self.addCleanup(sandbox.stop)

    def test_protocol_and_ref_validation(self):
        local = LocalFileSource(self.root)
        mem = MemorySource()
        self.assertIsInstance(local, SourceProvider)
        self.assertIsInstance(mem, SourceProvider)
        self.assertEqual(SourceRef("mem://cfg", "/timeout", "condition").use, "condition")
        for bad_uri in ("", "   "):
            with self.assertRaises(ValueError):
                SourceRef(bad_uri)
        with self.assertRaises(ValueError):
            SourceRef("mem://cfg", "no-slash")
        with self.assertRaises(ValueError):
            SourceRef("mem://cfg", "/x", "invalid")
        with self.assertRaises(ValueError):
            PeekResult("ok", None)

    def test_registry_dispatches_schemes_and_windows_paths(self):
        local = LocalFileSource(self.root)
        mem = MemorySource()
        reg = SourceRegistry([mem], default=local)
        (self.root / "data.json").write_text('{"a": 1}', encoding="utf-8")
        self.assertEqual(reg.normalize("data.json"), "data.json")
        self.assertEqual(reg.normalize("file://data.json"), "data.json")
        self.assertEqual(reg.normalize("mem://item/1/"), "mem://item/1")
        self.assertEqual(reg.schemes(), ("file", "mem"))
        self.assertTrue(reg.supports("data.json"))
        self.assertTrue(reg.supports("mem://item/1"))
        self.assertFalse(reg.supports("ftp://example.com/a"))
        with self.assertRaises(ValueError):
            reg.peek("ftp://example.com/a")
        with self.assertRaises(OutsideWorkspace):
            reg.normalize(str(self.root.parent / "outside.txt"))

    def test_workspace_peek_skips_read_when_remote_version_unchanged(self):
        mem = MemorySource()
        mem.put("mem://posting", {"status": "모집 중", "deadline": "2026-12-01", "q2_max_len": 1000}, version="etag-1")
        reg = SourceRegistry([mem], default=LocalFileSource(self.root))
        work = Workspace(self.root, registry=reg)
        target = self.root / "draft.md"
        target.write_text("초안\n", encoding="utf-8")
        work.observe("s1", "draft.md", "초안\n")
        work.observe_source("s1", "mem://posting")

        work.checkpoint(
            "s1",
            "draft.md",
            "지원서 수정",
            [
                SourceRef("mem://posting", "/deadline", "value"),
                SourceRef("mem://posting", "/q2_max_len", "condition"),
            ],
        )
        mem.peek_calls.clear()
        mem.read_calls.clear()

        result, = work.resume()
        self.assertEqual(result["verdict"], "KEEP")
        self.assertEqual(mem.peek_calls, ["mem://posting"])
        self.assertEqual(mem.read_calls, [])

        # Value field change -> single read, REFRESH verdict
        mem.put("mem://posting", {"status": "모집 중", "deadline": "2026-12-10", "q2_max_len": 1000}, version="etag-2")
        result, = work.resume()
        self.assertEqual(result["verdict"], "REFRESH")
        self.assertEqual(len(mem.read_calls), 1)
        self.assertEqual(result["changes"][0]["value"], "2026-12-10")

        # Condition field change -> REPLAN verdict
        mem.put("mem://posting", {"status": "모집 중", "deadline": "2026-12-10", "q2_max_len": 700}, version="etag-3")
        result, = work.resume()
        self.assertEqual(result["verdict"], "REPLAN")

        # Missing remote source -> BLOCK without calling read
        mem.read_calls.clear()
        mem.delete("mem://posting")
        result, = work.resume()
        self.assertEqual(result["verdict"], "BLOCK")
        self.assertEqual(mem.read_calls, [])

    def test_versionless_source_falls_back_to_content_hash(self):
        mem = MemorySource()
        mem.put("mem://feed", {"limit": 500}, version=None)
        reg = SourceRegistry([mem], default=LocalFileSource(self.root))
        work = Workspace(self.root, registry=reg)
        (self.root / "out.md").write_text("본문\n", encoding="utf-8")
        work.observe("s1", "out.md", "본문\n")
        work.observe_source("s1", "mem://feed")
        work.checkpoint("s1", "out.md", "본문 수정", [SourceRef("mem://feed", "/limit", "value")])

        # Unchanged content -> KEEP even though provider is versionless
        self.assertEqual(work.resume()[0]["verdict"], "KEEP")

        # Changed content -> REFRESH
        mem.put("mem://feed", {"limit": 300}, version=None)
        res, = work.resume()
        self.assertEqual(res["verdict"], "REFRESH")
        self.assertEqual(res["changes"][0]["value"], 300)

    def test_default_registry_and_public_exports(self):
        mem = MemorySource()
        reg = default_registry(self.root, extra=[mem])
        self.assertEqual(reg.schemes(), ("file", "github", "http", "https", "mem", "webdav", "webdavs"))
        self.assertTrue(reg.supports("notes.md"))
        self.assertIsInstance(reg.resolve("https://example.com/a")[0], HttpSource)
        self.assertIsInstance(reg.resolve("github://repos/o/r/issues/1")[0], GitHubSource)
        self.assertIsInstance(reg.resolve("webdavs://cal.example.com/a.ics")[0], WebDavCalendarSource)
        (self.root / "cfg.json").write_text('{"open": true}', encoding="utf-8")
        rules = [ToolContract("equals", "cfg.json", "/open", True)]
        base = capture_contracts(reg, rules)
        self.assertEqual(check_contracts(reg, rules, base)["verdict"], "KEEP")


if __name__ == "__main__":
    unittest.main()
