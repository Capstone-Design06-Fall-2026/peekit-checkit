import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from peekit_checkit import FileRef, Workspace, plugin_dir
from peekit_checkit.core.evidence import OutsideWorkspace
from peekit_checkit.core import start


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
        self.target.write_text("30초\n")
        self.ref = FileRef("settings.json", "/timeout_seconds")

    def write_config(self, timeout, theme="light"):
        self.config = self.root / "settings.json"
        self.config.write_text(json.dumps({"timeout_seconds": timeout, "theme": theme, "a/b": {"~n": [None]}}))

    def read(self, session, path):
        return self.work.observe(session, path.name, path.read_text())

    def test_project_copy_starts_off_and_old_records_stay_in_place(self):
        legacy = self.root / ".peekit"
        legacy.mkdir()
        old = legacy / "workspace.sqlite3"
        old.write_text("이전 작업의 보관 파일")
        self.assertFalse(self.work.enabled())
        self.assertFalse(self.work.db_file.exists())
        self.work.set_enabled(True)
        self.bind()
        reopened = Workspace(self.root)
        self.assertTrue(reopened.enabled())
        self.assertEqual(reopened.resume()[0]["verdict"], "KEEP")
        self.assertFalse(reopened.db_file.is_relative_to(self.root))
        other = self.root.parent / "second-project"
        other.mkdir()
        (other / ".peekit").mkdir()
        (other / ".peekit" / "workspace.sqlite3").write_bytes(self.work.db_file.read_bytes())
        self.assertFalse(Workspace(other).enabled())
        self.assertEqual(Workspace(other).resume(), [])
        self.assertEqual(old.read_text(), "이전 작업의 보관 파일")

    def test_opt_out_does_not_need_a_readable_database(self):
        self.work.set_enabled(True)
        connection = sqlite3.connect(self.work.db_file)
        with connection:
            connection.execute("CREATE VIEW stats AS SELECT 1 AS total")
        connection.close()
        with self.assertRaises(ValueError):
            self.work.resume()
        self.work.set_enabled(False)
        self.assertFalse(self.work.enabled())

    def test_launcher_requires_an_installed_runtime(self):
        with patch.dict(os.environ, {"PEEKIT_PYTHON": ""}), patch.object(start, "find_spec", return_value=None), \
                patch.object(start.shutil, "which", return_value=None) as lookup:
            with self.assertRaisesRegex(SystemExit, "PEEKIT_PYTHON"):
                start.interpreter()
            lookup.assert_called_once_with("peekit-checkit")

    def bind(self, refs=None):
        self.read("first", self.target)
        self.read("first", self.config)
        return self.work.checkpoint("first", "README.md", "기본 제한 시간 수정", [self.ref] if refs is None else refs)

    def test_keeps_unrelated_field_and_refreshes_only_bound_field(self):
        self.assertEqual(self.bind(), 1)
        self.write_config(30, "unrelated")
        self.assertEqual(Workspace(self.root).resume()[0]["verdict"], "KEEP")
        self.write_config(60, "unrelated")
        result, = self.work.resume()
        self.assertEqual(result["verdict"], "REFRESH")
        self.assertEqual([(x["pointer"], x["value"]) for x in result["changes"]], [("/timeout_seconds", 60)])
        self.assertNotIn("unrelated", json.dumps(result))
        self.assertEqual(self.work.begin_write("next", "edit", "README.md"), result)
        self.read("next", self.config)
        self.assertEqual(self.work.checkpoint("next", "README.md", result["action"], [self.ref], 1), 2)
        self.assertIsNone(self.work.begin_write("next", "new-call", "README.md"))
        self.target.write_text("60초\n")
        self.work.finish_write("next", "new-call", True)
        self.assertEqual(self.work.resume(), [])

    def test_condition_whole_file_missing_and_bad_pointer(self):
        self.bind([FileRef("settings.json", "/timeout_seconds", "condition"), FileRef("settings.json", "/a~1b/~0n/0")])
        self.write_config(60)
        self.assertEqual(self.work.resume()[0]["verdict"], "REPLAN")
        self.config.write_text('{"timeout_seconds": 60}')
        self.assertEqual(self.work.resume()[0]["verdict"], "BLOCK")
        self.config.unlink()
        self.assertEqual(self.work.resume()[0]["verdict"], "BLOCK")
        self.write_config(30)
        self.read("other", self.config)
        self.work.checkpoint("other", "notes.md", "노트 작성", [FileRef("settings.json")])
        self.write_config(30, "dark")
        self.assertEqual(next(x for x in self.work.resume() if x["target"] == "notes.md")["verdict"], "REPLAN")
        for bad in ("field", "/bad~2escape"):
            with self.assertRaises(ValueError):
                FileRef("settings.json", bad)

    def test_unobserved_partial_changed_or_retargeted_files(self):
        self.read("s", self.target)
        self.assertFalse(self.work.observe("s", "settings.json", "just a part"))
        with self.assertRaises(ValueError):
            self.work.checkpoint("s", "README.md", "기본값", [self.ref])
        self.read("s", self.config)
        self.write_config(42)
        with self.assertRaises(ValueError):
            self.work.checkpoint("s", "README.md", "기본값", [self.ref])
        with self.assertRaises(OutsideWorkspace):
            self.work.observe("s", str(self.root.parent / "elsewhere.txt"), "")
        self.bind()
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "other.txt"
            outside.write_text("private")
            self.target.unlink()
            self.target.symlink_to(outside)
            self.assertEqual(self.work.resume()[0]["verdict"], "BLOCK")
            with self.assertRaises(ValueError):
                self.work.begin_write("s", "id", "README.md")

    def test_retry_concurrent_edit_and_last_moment_changes(self):
        self.bind()
        self.assertEqual(self.bind(), 1)
        self.assertEqual(self.work.resume()[0]["verdict"], "KEEP")
        self.target.write_text("다른 편집자의 작업")
        self.assertEqual(self.work.begin_write("s", "id", "README.md")["verdict"], "BLOCK")
        self.read("s", self.target)
        self.work.checkpoint("s", "README.md", "새 대상 재검토", [self.ref], 1)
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
        self.work.checkpoint("s", "new.md", "새 문장", [self.ref], task_id="2")
        self.assertEqual(self.work.resume()[0]["target"], "new.md")
        self.work.close_task("s", "2", deleted=True)
        self.assertEqual(self.work.resume(), [])

    def test_native_completion_needs_matching_write_and_task(self):
        self.read("s", self.target)
        self.read("s", self.config)
        self.work.checkpoint("s", "README.md", "기본값", [self.ref], task_id="2")
        self.work.close_task("s", "2", deleted=False)
        self.assertEqual(len(self.work.resume()), 1)
        self.work.begin_write("s", "first", "README.md")
        self.target.write_text("30초입니다.\n")
        self.work.finish_write("s", "first", True, complete=False, content="30초입니다.\n")
        self.work.close_task("other", "2", deleted=False)
        self.assertEqual(len(self.work.resume()), 1)
        self.work.close_task("s", "2", deleted=False)
        self.assertEqual(self.work.resume(), [])

    def test_commands_from_installed_hook_manifest(self):
        root = plugin_dir()
        hooks = json.loads((root / "hooks/hooks.json").read_text())["hooks"]
        def invoke(event, tool=None, args=None, response=None, session="one", call="id"):
            command = hooks[event][0]["hooks"][0]["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(root))
            data = dict(hook_event_name=event, cwd=str(self.root), session_id=session, tool_use_id=call,
                        tool_name=tool, tool_input=args or {}, tool_response=response or {})
            run = subprocess.run(shlex.split(command), cwd=self.root, input=json.dumps(data),
                                 text=True, capture_output=True, check=True,
                                 env={"PATH":os.environ["PATH"], "CLAUDE_PROJECT_DIR":str(self.root), **self.state_env})
            return json.loads(run.stdout or "{}").get("hookSpecificOutput", {})
        legacy = self.root / ".peekit"
        legacy.mkdir()
        (legacy / "workspace.sqlite3").write_text("작업 기록 보관본")
        self.assertEqual(invoke("UserPromptSubmit"), {})
        self.assertEqual(invoke("PreToolUse", "Edit", {"file_path": str(self.target)}), {})
        self.assertFalse(self.work.db_file.exists())
        self.work.set_enabled(True)
        self.assertIn("TaskCreate", invoke("UserPromptSubmit")["additionalContext"])
        self.assertEqual(invoke("UserPromptSubmit"), {})
        args = {"subject":"기본값 문서", "metadata":{"peekit":{"target":"README.md","sources":[
                {"path":"settings.json","pointer":"/timeout_seconds"}]}}}
        # A declared but unobserved source prevents the native write even after a restart.
        err = invoke("PostToolUse", "TaskCreate", args, {"task":{"id":"1"}})
        self.assertIn("확인 필요", err["additionalContext"])
        self.assertNotIn("README.md", err["additionalContext"])
        write = {"file_path":str(self.target)}
        self.assertEqual(invoke("PreToolUse","Write",write,session="two")["permissionDecision"], "deny")
        for path in (self.target,self.config):
            info = {"type":"text","file":{"filePath":str(path),"content":path.read_text().rstrip("\n"),
                    "numLines":1,"startLine":1,"totalLines":1}}
            self.assertEqual(invoke("PostToolUse","Read",{"file_path":str(path)},info), {})
        ok = invoke("PostToolUse","TaskUpdate",args,{"success":True})
        self.assertIn("revision 1",ok["additionalContext"])
        self.assertNotIn("README.md", ok["additionalContext"])
        self.write_config("보통 속도")
        resumed = invoke("UserPromptSubmit",session="two")["additionalContext"]
        self.assertIn("REFRESH",resumed)
        for item in ("보통 속도", "기본값 문서", "timeout_seconds", "README.md"):
            self.assertNotIn(item, resumed)
        self.assertEqual(invoke("UserPromptSubmit",session="two"), {})
        denied = invoke("PreToolUse","Edit",write,session="two")
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn("REFRESH", denied["permissionDecisionReason"])
        for item in ("보통 속도", "기본값 문서", "timeout_seconds", "README.md"):
            self.assertNotIn(item, denied["permissionDecisionReason"])
        self.work.set_enabled(False)
        self.assertEqual(invoke("PreToolUse","Edit",write,session="two"), {})


if __name__ == "__main__":
    unittest.main()
