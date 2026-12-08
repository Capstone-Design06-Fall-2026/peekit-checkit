import asyncio
import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.stdio import stdio_client

from fake_llm import FakeLLM, condition, spec, value, watch
from peekit_checkit import Workspace
from peekit_checkit.core.evidence import OutsideWorkspace
from peekit_checkit.core.llm import LLMError
from peekit_checkit.runtime import host
from peekit_checkit.runtime.drafts import DraftWorkspace
from peekit_checkit.runtime.server import create_server
from peekit_checkit.runtime.state import MARK_REFRESH, MARK_TTL, SessionMarks
from peekit_checkit.runtime.workspace import SCHEMA, SchemaVersionError
from plugin import hooks as plugin_hooks
from plugin import manifest, server_params

REQUEST = "설정 파일의 제한 시간을 README에 적어 줘."
# What the internal model writes for that request: the README states the configured timeout.
TIMEOUT = spec(bindings=[value("timeout", "settings.json", "/timeout_seconds")])


def fill(template: dict, data: dict) -> dict:
    """The arguments Claude Code passes an mcp_tool hook: a whole "${field}" becomes that field of the hook
    input with its JSON type, or "" when the event has no such field."""
    return {k: data.get(v[2:-1], "") if v.startswith("${") and v.endswith("}") else v
            for k, v in template.items()}


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        state_home = str(Path(temp.name) / "user-state")
        self.state_env = {"XDG_STATE_HOME": state_home, "LOCALAPPDATA": state_home}
        sandbox = patch.dict(os.environ, self.state_env)
        sandbox.start()
        self.addCleanup(sandbox.stop)
        self.work = Workspace(self.root)
        self.write_config(30)
        self.target = self.root / "README.md"
        self.target.write_text("30초\n", encoding="utf-8")
        self.llm = FakeLLM(TIMEOUT)

    def write_config(self, timeout, theme="light"):
        self.config = self.root / "settings.json"
        self.config.write_text(json.dumps({"timeout_seconds": timeout, "theme": theme, "a/b": {"~n": [None]}}), encoding="utf-8")

    def read(self, session, path):
        return self.work.observe(session, path.name, path.read_text(encoding="utf-8"))

    def test_project_copy_starts_off_and_old_records_stay_in_place(self):
        legacy = self.root / ".peekit"
        legacy.mkdir()
        old = legacy / "workspace.sqlite3"
        old.write_text("이전 작업의 보관 파일", encoding="utf-8")
        self.assertFalse(self.work.enabled())
        self.assertFalse(self.work.db_file.exists())
        self.work.set_enabled(True)
        self.bind()
        reopened = Workspace(self.root)
        # A new session starts off, while the saved plan stays for whichever session turns PeekIt on.
        self.assertFalse(reopened.enabled())
        self.assertEqual(reopened.resume()[0]["verdict"], "KEEP")
        self.assertFalse(reopened.db_file.is_relative_to(self.root))
        other = self.root.parent / "second-project"
        other.mkdir()
        (other / ".peekit").mkdir()
        (other / ".peekit" / "workspace.sqlite3").write_bytes(self.work.db_file.read_bytes())
        self.assertFalse(Workspace(other).enabled())
        self.assertEqual(Workspace(other).resume(), [])
        self.assertEqual(old.read_text(encoding="utf-8"), "이전 작업의 보관 파일")

    def test_opt_out_does_not_need_a_readable_database(self):
        self.work.set_enabled(True)
        self.work.db_file.parent.mkdir(parents=True)
        connection = sqlite3.connect(self.work.db_file)
        with connection:
            connection.execute("CREATE VIEW stats AS SELECT 1 AS total")
        connection.close()
        with self.assertRaises(ValueError):
            self.work.resume()
        self.work.set_enabled(False)
        self.assertFalse(self.work.enabled())

    def test_mode_and_shown_verdict_belong_to_one_session(self):
        legacy = self.work.state.folder / "enabled"
        legacy.parent.mkdir(parents=True)
        legacy.touch()  # Earlier versions turned PeekIt on per folder with this file.
        self.assertFalse(self.work.enabled())
        other = Workspace(self.root)
        self.work.set_enabled(True)
        self.assertFalse(other.enabled())
        other.set_enabled(True)
        self.assertIsNotNone(host.prompt(other, "two", REQUEST))
        self.bind()
        self.write_config(60)
        denied = host.answer(self.work, {"hook_event_name": "PreToolUse", "session_id": "first", "cwd": str(self.root),
                                         "tool_name": "Edit", "tool_use_id": "e1",
                                         "tool_input": {"file_path": str(self.target)}})
        self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.work.shown["result"]["verdict"], "REFRESH")
        self.assertIsNone(other.shown)
        # Turning one session off and on leaves the other session's plan and records alone.
        self.work.set_enabled(False)
        self.work.set_enabled(True)
        self.assertEqual(other.resume()[0]["verdict"], "REFRESH")
        self.assertEqual(other.request("two"), REQUEST)
        update = host.prompt(other, "two", REQUEST)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("REFRESH", update)
        self.assertNotIn(host.GUIDE, update)  # The other session already has the guide.
        # A successful edit of the target clears what this session showed.
        self.read("first", self.config)
        self.save("first", values={"timeout": 60}, revision=1)
        self.assertIsNone(self.work.begin_write("first", "e2", "README.md"))
        self.target.write_text("60초\n", encoding="utf-8")
        self.work.finish_write("first", "e2", True)
        self.assertIsNone(self.work.shown)
        # A prompt with nothing pending clears it too.
        self.work.show({"target": "notes.md", "verdict": "BLOCK"})
        self.assertEqual(self.work.resume(), [])
        host.prompt(self.work, "first", "다음 일")
        self.assertIsNone(self.work.shown)

    def test_session_mode_survives_a_server_restart_in_the_same_session(self):
        marks = SessionMarks()
        first = Workspace(self.root, marks=marks)
        first.join("s1")
        self.assertFalse(first.enabled())
        first.set_enabled(True)
        first.join("s2")  # /clear: the same process serves a new session id
        # Claude Code starts the server again under either id: it continues on.
        for session in ("s1", "s2"):
            again = Workspace(self.root, marks=marks)
            again.join(session)
            self.assertTrue(again.enabled(), session)
        # Another session on the same folder stays off.
        other = Workspace(self.root, marks=marks)
        other.join("s3")
        self.assertFalse(other.enabled())
        # A later hook with a session id that is on turns a fresh process on too.
        other.join("s1")
        self.assertTrue(other.enabled())
        # Turning off clears every id this process served, so no restart turns it back on.
        first.set_enabled(False)
        for session in ("s1", "s2"):
            again = Workspace(self.root, marks=marks)
            again.join(session)
            self.assertFalse(again.enabled(), session)
        # A mark older than a day no longer counts and is swept.
        first.set_enabled(True)  # marks the current id, s2
        first.join("s1")  # /resume back to s1 while on: marked too
        old = time.time() - MARK_TTL - 10
        os.utime(marks.folder / "s1", (old, old))
        late = Workspace(self.root, marks=marks)
        late.join("s1")
        self.assertFalse(late.enabled())
        marks.sweep()
        self.assertFalse((marks.folder / "s1").exists())
        self.assertTrue((marks.folder / "s2").exists())
        # An "on" session keeps its mark fresh from its hooks.
        before = (marks.folder / "s2").stat().st_mtime
        first.join("s2", now=time.time() + MARK_REFRESH + 1)
        self.assertGreaterEqual((marks.folder / "s2").stat().st_mtime, before)
        self.assertFalse(marks.folder.is_relative_to(self.root))
        marks.write("../escape")
        self.assertFalse((marks.folder.parent / "escape").exists())

    def test_turning_on_through_a_resumed_session_does_not_mark_the_off_session(self):
        marks = SessionMarks()
        server = Workspace(self.root, marks=marks)
        server.join("A")  # A stays off
        marks.write("B")  # B was turned on in an earlier process
        server.join("B")  # /resume B in the same process
        self.assertTrue(server.enabled())
        self.assertFalse((marks.folder / "A").exists())
        self.assertTrue((marks.folder / "B").exists())
        # Resuming A later in a new process starts off.
        later = Workspace(self.root, marks=marks)
        later.join("A")
        self.assertFalse(later.enabled())
        # Turning on marks the current session only; turning off removes every mark this process wrote.
        later.set_enabled(True)
        self.assertTrue((marks.folder / "A").exists())
        server.join("C")
        server.set_enabled(False)
        self.assertEqual(sorted(p.name for p in marks.folder.iterdir()), ["A"])
        self.assertEqual(server.marked, {})

    def test_another_conversation_or_turning_off_clears_the_shown_verdict(self):
        self.work.join("A")
        self.work.show({"target": "README.md", "verdict": "BLOCK"})
        self.work.join("A")  # the same conversation (or a compaction) keeps it
        self.assertIsNotNone(self.work.shown)
        before = self.work.settled
        self.work.join("B")  # /clear or /resume
        self.assertIsNone(self.work.shown)
        self.assertGreater(self.work.settled, before)
        self.work.set_enabled(True)
        self.work.show({"target": "README.md", "verdict": "BLOCK"})
        self.work.set_enabled(False)
        self.assertIsNone(self.work.shown)
        # Successful edit also advances settled so an earlier draft verdict cannot resurface.
        self.work.set_enabled(True)
        self.bind()
        self.assertIsNone(self.work.begin_write("first", "c-ok", "README.md"))
        self.work.show({"target": "README.md", "verdict": "BLOCK"})
        before_ok = self.work.settled
        self.work.finish_write("first", "c-ok", True)
        self.assertIsNone(self.work.shown)
        self.assertGreater(self.work.settled, before_ok)

    def save(self, session, target="README.md", action="기본 제한 시간 수정", values=None, revision=0, **kw):
        values = {"timeout": json.loads(self.config.read_text(encoding="utf-8"))["timeout_seconds"]} if values is None else values
        return self.work.save_plan(self.llm, session=session, target=target, action=action,
                                   sources=["settings.json"], request=REQUEST, values=values,
                                   revision=revision, **kw)["revision"]

    def bind(self, rules=None, values=None):
        if rules is not None:
            self.llm = FakeLLM(rules)
        self.read("first", self.target)
        self.read("first", self.config)
        return self.save("first", values=values)

    def test_keeps_unrelated_field_and_refreshes_only_bound_field(self):
        self.assertEqual(self.bind(), 1)
        self.write_config(30, "unrelated")
        self.assertEqual(Workspace(self.root).resume()[0]["verdict"], "KEEP")
        self.write_config(60, "unrelated")
        result, = self.work.resume()
        self.assertEqual(result["verdict"], "REFRESH")
        self.assertEqual([(x["path"], x["pointer"], x["value"]) for x in result["changes"]],
                         [("settings.json", "/timeout_seconds", {"timeout": 60})])
        self.assertNotIn("unrelated", json.dumps(result))
        self.assertEqual(self.work.begin_write("next", "edit", "README.md"), result)
        self.read("next", self.config)
        self.assertEqual(self.save("next", action=result["action"], revision=1), 2)
        self.assertIsNone(self.work.begin_write("next", "new-call", "README.md"))
        self.target.write_text("60초\n", encoding="utf-8")
        self.work.finish_write("next", "new-call", True)
        self.assertEqual(self.work.resume(), [])

    def test_watch_condition_missing_value_and_whole_file(self):
        self.bind(spec(watches=[watch("settings.json", "/timeout_seconds")],
                       bindings=[value("marker", "settings.json", "/a~1b/~0n/0")]), values={"marker": None})
        self.write_config(60)
        self.assertEqual(self.work.resume()[0]["verdict"], "REPLAN")
        self.config.write_text('{"timeout_seconds": 60}', encoding="utf-8")
        self.assertEqual(self.work.resume()[0]["verdict"], "BLOCK")
        self.config.unlink()
        self.assertEqual(self.work.resume()[0]["verdict"], "BLOCK")
        self.write_config(30)
        self.llm = FakeLLM(spec(watches=[watch("settings.json")]))
        self.read("other", self.config)
        self.save("other", target="notes.md", action="노트 작성", values={})
        self.write_config(30, "dark")
        self.assertEqual(next(x for x in self.work.resume() if x["target"] == "notes.md")["verdict"], "REPLAN")
        self.llm = FakeLLM(spec(conditions=[condition("settings.json", "/theme", "==", "dark", "어두운 테마일 때만")]))
        self.read("other", self.config)
        self.save("other", target="theme.md", action="테마 안내", values={})
        self.write_config(30, "light")
        theme = next(x for x in self.work.resume() if x["target"] == "theme.md")
        self.assertEqual(theme["verdict"], "BLOCK")
        self.assertIn("어두운 테마일 때만", theme["changes"][0]["reason"])

    def test_preprocessing_failure_is_stored_and_blocks(self):
        self.read("s", self.target)
        self.read("s", self.config)
        wrong = spec(bindings=[value("timeout", "settings.json", "/missing")])
        saved = self.work.save_plan(FakeLLM(wrong), session="s", target="README.md", action="기본값",
                                    sources=["settings.json"], request=REQUEST, values={"timeout": 30})
        self.assertFalse(saved["registered"])
        self.assertIn("/missing", saved["errors"][0])
        self.assertEqual(len(saved["usage"]), 2)
        blocked, = self.work.resume()
        self.assertEqual(blocked["verdict"], "BLOCK")
        self.assertIn("전처리 실패", blocked["changes"][0]["reason"])
        self.assertEqual(self.work.begin_write("s", "id", "README.md")["verdict"], "BLOCK")
        with self.assertRaisesRegex(ValueError, "요청"):
            self.work.save_plan(self.llm, session="s", target="README.md", action="기본값",
                                sources=["settings.json"], request=" ", revision=1)
        self.assertEqual(self.save("s", revision=1), 2)
        self.assertEqual(self.work.resume()[0]["verdict"], "KEEP")
        prompt = self.llm.prompts[-1]
        self.assertIn(REQUEST, prompt)
        self.assertIn('uri="settings.json"', prompt)
        self.assertIn("README.md", prompt)

    def test_old_records_become_gaps(self):
        self.work.set_enabled(True)
        self.work.db_file.parent.mkdir(parents=True)
        old = sqlite3.connect(self.work.db_file)
        with old:
            old.execute("""CREATE TABLE plans (target TEXT PRIMARY KEY, revision INTEGER NOT NULL, label TEXT NOT NULL,
                           baseline TEXT, sources TEXT NOT NULL, pending INTEGER NOT NULL)""")
            old.execute("INSERT INTO plans VALUES ('README.md', 3, '기본값', NULL, '[]', 1)")
            old.execute("PRAGMA user_version=4")
        old.close()
        gap, = self.work.resume()
        self.assertEqual((gap["target"], gap["verdict"]), ("README.md", "BLOCK"))
        self.assertIn("peekit_save_plan", gap["changes"][0]["reason"])
        self.read("s", self.target)
        self.read("s", self.config)
        self.assertEqual(self.save("s"), 1)
        self.assertEqual(self.work.resume()[0]["verdict"], "KEEP")

    def test_unobserved_partial_changed_or_retargeted_files(self):
        self.read("s", self.target)
        self.assertFalse(self.work.observe("s", "settings.json", "just a part"))
        with self.assertRaises(ValueError):
            self.save("s", values={})
        self.read("s", self.config)
        self.write_config(42)
        with self.assertRaises(ValueError):
            self.save("s", values={})
        self.assertEqual(self.llm.prompts, [])
        with self.assertRaises(OutsideWorkspace):
            self.work.observe("s", str(self.root.parent / "elsewhere.txt"), "")
        self.bind()
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "other.txt"
            outside.write_text("private", encoding="utf-8")
            self.target.unlink()
            self.target.symlink_to(outside)
            self.assertEqual(self.work.resume()[0]["verdict"], "BLOCK")
            with self.assertRaises(ValueError):
                self.work.begin_write("s", "id", "README.md")

    def test_retry_concurrent_edit_and_last_moment_changes(self):
        self.bind()
        self.assertEqual(self.bind(), 1)
        self.assertEqual(self.work.resume()[0]["verdict"], "KEEP")
        self.target.write_text("다른 편집자의 작업", encoding="utf-8")
        self.assertEqual(self.work.begin_write("s", "id", "README.md")["verdict"], "BLOCK")
        self.read("s", self.target)
        self.save("s", action="새 대상 재검토", revision=1)
        def reserve(session):
            try:
                return self.work.begin_write(session, session, "README.md") is None
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            winners = list(pool.map(reserve, ["one", "two"]))
        self.assertEqual(sum(winners), 1)
        winner = ["one","two"][winners.index(True)]
        self.work.finish_write("someone-else", winner, True)
        self.assertEqual(self.work.resume()[0]["revision"], 2)
        self.work.finish_write(winner, winner, False)
        self.assertIsNone(self.work.begin_write("retry", "call", "README.md"))
        self.work.finish_write("retry", "call", True)
        self.assertEqual(self.work.resume(), [])

    def test_plain_tasks_and_host_edits_without_field_metadata(self):
        self.work.note_task("one", "1", "안내 문장 정리")
        unbound, = self.work.resume()
        self.assertEqual((unbound["kind"], unbound["verdict"]), ("unbound", "BLOCK"))
        self.work.close_task("one", "1", deleted=False)
        self.assertEqual(self.work.resume(), [])
        # A native edit without a dependency declaration retains its normal host permissions.
        self.assertIsNone(self.work.begin_write("s", "plain", "README.md"))
        self.work.finish_write("s", "plain", False)
        self.read("s", self.target)
        self.target.unlink()
        with self.assertRaises(ValueError):
            self.work.begin_write("s", "stale", "README.md")
        self.read("s", self.config)
        self.save("s", target="new.md", action="새 문장", task_id="2")
        self.assertEqual(self.work.resume()[0]["target"], "new.md")
        self.work.close_task("s", "2", deleted=True)
        self.assertEqual(self.work.resume(), [])

    def test_native_completion_needs_matching_write_and_task(self):
        self.read("s", self.target)
        self.read("s", self.config)
        self.save("s", action="기본값", task_id="2")
        self.work.close_task("s", "2", deleted=False)
        self.assertEqual(len(self.work.resume()), 1)
        self.work.begin_write("s", "first", "README.md")
        self.target.write_text("30초입니다.\n", encoding="utf-8")
        self.work.finish_write("s", "first", True, complete=False, content="30초입니다.\n")
        self.work.close_task("other", "2", deleted=False)
        self.assertEqual(len(self.work.resume()), 1)
        self.work.close_task("s", "2", deleted=False)
        self.assertEqual(self.work.resume(), [])

    def test_hooks_from_installed_manifest_reach_the_plugin_server(self):
        plugin = manifest()
        (key,) = plugin["mcpServers"]
        hooks = plugin_hooks()
        params = server_params(self.root, {"CLAUDE_PROJECT_DIR": str(self.root), **self.state_env,
                                           **{k: os.environ[k] for k in ("USERPROFILE",) if k in os.environ}})

        async def exercise():
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()

                async def invoke(event, tool=None, args=None, response=None, session="one", call="id", prompt=None):
                    hook, = hooks[event][0]["hooks"]
                    self.assertEqual((hook["type"], hook["server"]), ("mcp_tool", f"plugin:{plugin['name']}:{key}"))
                    data = dict(hook_event_name=event, cwd=str(self.root), session_id=session, tool_use_id=call,
                                tool_name=tool, tool_input=args or {}, tool_response=response or {})
                    if prompt is not None:
                        data["prompt"] = prompt
                    result = await client.call_tool(hook["tool"], fill(hook["input"], data))
                    self.assertFalse(result.is_error, result.content)
                    return json.loads(result.content[0].text).get("hookSpecificOutput", {})

                # The model is not offered the hook tool.
                listed = {t.name: t for t in (await client.list_tools()).tools}
                self.assertEqual(listed[hooks["PreToolUse"][0]["hooks"][0]["tool"]].meta, {"ui": {"visibility": ["app"]}})
                self.assertTrue(all("ui" not in (t.meta or {}) for name, t in listed.items() if name != "peekit_hook"))

                legacy = self.root / ".peekit"
                legacy.mkdir()
                (legacy / "workspace.sqlite3").write_text("작업 기록 보관본", encoding="utf-8")
                self.assertEqual(await invoke("UserPromptSubmit", prompt=REQUEST), {})
                self.assertEqual(await invoke("PreToolUse", "Edit", {"file_path": str(self.target)}), {})
                self.assertFalse(self.work.db_file.exists())
                # PeekIt is on for the server's own session, not for a Workspace another process opens.
                self.work.set_enabled(True)
                self.assertEqual(await invoke("PreToolUse", "Edit", {"file_path": str(self.target)}), {})
                await client.call_tool("peekit_set_mode", {"on": True})
                self.assertIn("peekit_save_plan", (await invoke("UserPromptSubmit", prompt=REQUEST))["additionalContext"])
                self.assertEqual(await invoke("UserPromptSubmit", prompt="README도 같이 고쳐 줘."), {})
                self.assertEqual(await invoke("PostToolUse", "TaskCreate", {"subject": "기본값 문서"}, {"task": {"id": "1"}}), {})
                # The save tool gets the user's words and the session from the hook, whatever the agent passed.
                save = {"target": "README.md", "action": "기본값 문서", "sources": ["settings.json"],
                        "values": {"timeout": 30}, "task_id": "1", "request": "에이전트가 요약한 요청", "session": "fake"}
                injected = (await invoke("PreToolUse", "mcp__plugin_peekit_peekit__peekit_save_plan", save))["updatedInput"]
                self.assertEqual(injected["request"], REQUEST + "\n\nREADME도 같이 고쳐 줘.")
                self.assertEqual((injected["session"], injected["values"]), ("one", {"timeout": 30}))
                draft = (await invoke("PreToolUse", "mcp__peekit__peekit_save_draft", {"posting": "공고.json"}))["updatedInput"]
                self.assertEqual((draft["request"], "session" in draft), (injected["request"], False))

                def server_save():
                    return self.work.save_plan(self.llm, session=injected["session"], target=injected["target"],
                                               action=injected["action"], sources=injected["sources"],
                                               request=injected["request"], values=injected["values"],
                                               task_id=injected["task_id"])
                # A source the session has not read prevents the save.
                with self.assertRaisesRegex(ValueError, "다시 읽어"):
                    server_save()
                for path in (self.target, self.config):
                    info = {"type": "text", "file": {"filePath": str(path), "content": path.read_text(encoding="utf-8").rstrip("\n"),
                                                     "numLines": 1, "startLine": 1, "totalLines": 1}}
                    self.assertEqual(await invoke("PostToolUse", "Read", {"file_path": str(path)}, info), {})
                self.assertEqual(server_save()["revision"], 1)
                write = {"file_path": str(self.target)}
                self.assertEqual(await invoke("PreToolUse", "Write", write, call="ok"), {})
                await invoke("PostToolUseFailure", "Write", write, call="ok")
            return write

        write = asyncio.run(exercise())
        self.write_config("보통 속도")

        async def after_restart():
            # The edit stays guarded in a new server process.
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()

                async def invoke(event, tool=None, args=None, session="two", prompt=None):
                    hook, = hooks[event][0]["hooks"]
                    data = dict(hook_event_name=event, cwd=str(self.root), session_id=session, tool_use_id="id",
                                tool_name=tool, tool_input=args or {})
                    if prompt is not None:
                        data["prompt"] = prompt
                    result = await client.call_tool(hook["tool"], fill(hook["input"], data))
                    return json.loads(result.content[0].text).get("hookSpecificOutput", {})

                # A new server process is a new session: off until it is turned on, the saved plan kept.
                self.assertEqual(await invoke("PreToolUse", "Edit", write), {})
                await client.call_tool("peekit_set_mode", {"on": True})
                resumed = (await invoke("UserPromptSubmit", prompt="이어서 해 줘"))["additionalContext"]
                self.assertIn("REFRESH", resumed)
                for item in ("보통 속도", "기본값 문서", "timeout_seconds", "README.md"):
                    self.assertNotIn(item, resumed)
                self.assertEqual(await invoke("UserPromptSubmit", prompt="이어서 해 줘"), {})
                denied = await invoke("PreToolUse", "Edit", write)
                self.assertEqual(denied["permissionDecision"], "deny")
                self.assertIn("REFRESH", denied["permissionDecisionReason"])
                for item in ("보통 속도", "기본값 문서", "timeout_seconds", "README.md"):
                    self.assertNotIn(item, denied["permissionDecisionReason"])
                await client.call_tool("peekit_set_mode", {"on": False})
                self.assertEqual(await invoke("PreToolUse", "Edit", write), {})

        asyncio.run(after_restart())

    def test_hook_catches_unexpected_exceptions_as_fail_safe(self):
        pre = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(self.root),
               "tool_name": "Edit", "tool_input": {"file_path": str(self.target)}, "tool_use_id": "call-1"}
        post = {"hook_event_name": "PostToolUse", "session_id": "s", "cwd": str(self.root),
                "tool_name": "Read", "tool_input": {"file_path": str(self.target)}, "tool_response": {}}
        for exc in (subprocess.TimeoutExpired(["gh"], 10), LLMError("model failed"), RuntimeError("unexpected")):
            with patch.object(host, "handle", side_effect=exc):
                denied = host.answer(self.work, pre)["hookSpecificOutput"]
                self.assertEqual(denied["permissionDecision"], "deny")
                self.assertIn("확인 필요", denied["permissionDecisionReason"])
                noted = host.answer(self.work, post)["hookSpecificOutput"]
                self.assertIn("확인 필요", noted["additionalContext"])
        with patch.object(host, "handle", side_effect=OutsideWorkspace("outside")):
            self.assertEqual(host.answer(self.work, pre), {})

    def test_hooks_manifest_blocks_only_pre_tool_use_on_failure(self):
        hooks = plugin_hooks()
        pre_hook, = hooks["PreToolUse"][0]["hooks"]
        self.assertEqual(pre_hook.get("onFailure"), "block")
        for event in ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure"):
            hook, = hooks[event][0]["hooks"]
            self.assertNotIn("onFailure", hook)

    def test_newer_schema_version_raises_schema_version_error_and_guides_restart(self):
        self.work.set_enabled(True)
        self.work.db_file.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.work.db_file)
        try:
            db.execute(f"PRAGMA user_version={SCHEMA + 1}")
            db.commit()
        finally:
            db.close()
        with self.assertRaises(SchemaVersionError) as raised:
            self.work.resume()
        self.assertIsInstance(raised.exception, ValueError)
        self.assertEqual((raised.exception.found, raised.exception.supported), (SCHEMA + 1, SCHEMA))
        self.assertIn("재시작", str(raised.exception))

        pre = host.answer(self.work, {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(self.root),
                                      "tool_name": "Edit", "tool_input": {"file_path": str(self.target)},
                                      "tool_use_id": "call-1"})["hookSpecificOutput"]
        self.assertEqual(pre["permissionDecision"], "deny")
        self.assertIn("재시작", pre["permissionDecisionReason"])

        prompt = host.answer(self.work, {"hook_event_name": "UserPromptSubmit", "session_id": "s",
                                         "cwd": str(self.root), "prompt": "계속해 줘"})["hookSpecificOutput"]
        self.assertIn("재시작", prompt["additionalContext"])

        # Opt-out still works without opening the newer database.
        self.work.set_enabled(False)
        self.assertFalse(self.work.enabled())

    def test_peekit_hook_denies_pre_tool_use_on_entry_error(self):
        server = create_server(DraftWorkspace(self.root))
        with patch.object(Workspace, "join", side_effect=RuntimeError("join boom")):
            blocks = asyncio.run(server.call_tool("peekit_hook", {
                "hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(self.root),
                "tool_name": "Edit", "tool_input": {"file_path": str(self.target)}, "tool_use_id": "call-1",
            }))
        text = blocks[0].text if isinstance(blocks, list) else blocks.content[0].text
        out = json.loads(text)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
