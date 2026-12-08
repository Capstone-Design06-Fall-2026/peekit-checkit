"""External sources at runtime: the read tool, the native hooks and per-host request headers."""

import asyncio
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from fake_llm import FakeLLM, spec, value
from peekit_checkit import Workspace
from peekit_checkit.core.http_source import authorize
from peekit_checkit.runtime import host
from peekit_checkit.runtime.drafts import DraftWorkspace
from peekit_checkit.runtime.server import create_server
from peekit_checkit.runtime.source_config import configured_registry, host_headers, sources_config_path

READ_TOOL = "mcp__plugin_peekit_peekit__peekit_read_source"
SAVE_TOOL = "mcp__plugin_peekit_peekit__peekit_save_plan"
REQUEST = "이슈의 마감일을 일정 문서에 옮겨 적어 줘."


class Issue(BaseHTTPRequestHandler):
    body = b""
    etag = ""

    def log_message(self, *args):
        pass

    def _send(self, body: bool):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.body)))
        self.send_header("ETag", self.etag)
        self.end_headers()
        if body:
            self.wfile.write(self.body)

    def do_GET(self):
        self._send(True)

    def do_HEAD(self):
        self._send(False)


class ExternalRuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        self.state = Path(temp.name) / "user-state"
        sandbox = patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state), "LOCALAPPDATA": str(self.state)})
        sandbox.start()
        self.addCleanup(sandbox.stop)
        self.target = self.root / "schedule.md"
        self.target.write_text("마감 12/11\n", encoding="utf-8")
        self.publish({"due": "12/11", "title": "데모"}, '"v1"')
        server = ThreadingHTTPServer(("127.0.0.1", 0), Issue)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}/issues/12"
        self.work = Workspace(self.root, registry=configured_registry(self.root))
        self.work.set_enabled(True)
        self.hook("UserPromptSubmit", None, prompt=REQUEST)
        self.server = create_server(DraftWorkspace(self.root, llm=FakeLLM(spec(bindings=[value("due", self.url, "/due")]))))
        asyncio.run(self.server.call_tool("peekit_set_mode", {"on": True}))  # PeekIt is on per server session.

    def publish(self, issue, etag):
        Issue.body = json.dumps(issue).encode()
        Issue.etag = etag

    def hook(self, event, tool, args=None, response=None, call="call", prompt=None):
        data = dict(hook_event_name=event, cwd=str(self.root), session_id="s", tool_use_id=call,
                    tool_name=tool, tool_input=args or {}, tool_response=response or {}, prompt=prompt)
        return host.handle(self.work, data).get("hookSpecificOutput", {})

    def read_target(self):
        content = self.target.read_text(encoding="utf-8").rstrip("\n")
        info = {"type": "text", "file": {"filePath": str(self.target), "content": content,
                                         "numLines": 1, "startLine": 1, "totalLines": 1}}
        self.hook("PostToolUse", "Read", {"file_path": str(self.target)}, info)

    def read_source(self):
        out = asyncio.run(self.server.call_tool("peekit_read_source", {"uri": self.url}))
        blocks = [{"type": b.type, "text": b.text} for b in out.content]
        self.hook("PostToolUse", READ_TOOL, {"uri": self.url}, blocks)
        return json.loads(blocks[0]["text"])

    def plan(self):
        """What Claude Code does: the PreToolUse hook fills the request and session, then the server saves."""
        args = {"target": "schedule.md", "action": "일정 문서 갱신", "sources": [self.url], "values": {"due": "12/11"}}
        args = self.hook("PreToolUse", SAVE_TOOL, args)["updatedInput"]
        try:
            out = asyncio.run(self.server.call_tool("peekit_save_plan", args))
        except ToolError as err:
            raise ValueError(str(err)) from err
        return json.loads(out.content[0].text)

    def edit(self, call):
        return self.hook("PreToolUse", "Edit", {"file_path": str(self.target)}, call=call)

    def test_changed_external_source_blocks_the_file_edit(self):
        self.read_target()
        result = self.read_source()
        self.assertEqual((result["version"], json.loads(result["content"])["due"]), ('etag:"v1"', "12/11"))
        saved = self.plan()
        self.assertEqual((saved["revision"], saved["registered"]), (1, True))
        self.publish({"due": "12/11", "title": "최종 데모"}, '"v2"')
        self.assertEqual(self.edit("unrelated-field"), {})
        self.hook("PostToolUseFailure", "Edit", {"file_path": str(self.target)}, call="unrelated-field")
        self.publish({"due": "12/18", "title": "최종 데모"}, '"v3"')
        denied = self.edit("changed-field")
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("REFRESH", denied["permissionDecisionReason"])
        self.assertNotIn("12/18", denied["permissionDecisionReason"])

    def test_external_source_must_be_read_through_peekit_first(self):
        self.read_target()
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(self.edit("call"), {})  # Nothing saved yet: a plain edit of a file read in this session.
        self.hook("PostToolUseFailure", "Edit", {"file_path": str(self.target)}, call="call")
        self.read_source()
        self.assertEqual(self.plan()["revision"], 1)

    def test_external_target_is_rejected(self):
        self.read_source()
        for call in (lambda: self.work.checkpoint("s", self.url, "외부 수정", {}),
                     lambda: self.work.save_plan(None, session="s", target=self.url, action="외부 수정",
                                                 sources=[self.url], request=REQUEST)):
            with self.assertRaisesRegex(ValueError, "작업 폴더 안의 파일"):
                call()

    def test_headers_come_from_the_user_config_with_environment_values(self):
        lookup = host_headers(sources_config_path())
        self.assertEqual(lookup("api.example.com"), {})
        sources_config_path().parent.mkdir(parents=True, exist_ok=True)
        sources_config_path().write_text(json.dumps(
            {"headers": {"api.example.com": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "EXAMPLE_TOKEN"):
            lookup("api.example.com")
        with patch.dict(os.environ, {"EXAMPLE_TOKEN": "secret"}):
            self.assertEqual(lookup("api.example.com"), {"Authorization": "Bearer secret"})
            self.assertEqual(lookup("other.example.com"), {})
            request = urllib.request.Request("https://api.example.com/issues/12")
            authorize(request, lookup)
            # Unredirected headers are not copied to the target of a redirect.
            self.assertEqual(request.unredirected_hdrs, {"Authorization": "Bearer secret"})
            self.assertNotIn("Authorization", request.headers)
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                authorize(urllib.request.Request("http://api.example.com/issues/12"), lookup)
        sources_config_path().write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "소스 설정 파일"):
            lookup("api.example.com")


if __name__ == "__main__":
    unittest.main()
