import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from peekit_checkit.core.llm import LLMError
from peekit_checkit.providers import session
from peekit_checkit.runtime import channel as channel_module
from peekit_checkit.runtime.channel import ChannelError, LocalChannel, channels_folder

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


class ChannelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp.name, "LOCALAPPDATA": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        wait = patch.object(channel_module, "POLL_WAIT", 1)
        wait.start()
        self.addCleanup(wait.stop)
        self.channel = LocalChannel()
        self.channel.start()
        self.addCleanup(self.channel.close)

    def request(self, method, path, body=None, *, token=None, host=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.channel.port, timeout=10)
        h = {"Host": host or f"127.0.0.1:{self.channel.port}",
             "Authorization": f"Bearer {self.channel.token if token is None else token}", **(headers or {})}
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=h)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, (json.loads(raw) if raw else None)

    def plugin(self, answer):
        """A stand-in for the plugin's relay: take one job and answer it."""
        def run():
            status, job = self.request("GET", "/llm/job")
            if status == 200:
                self.request("POST", "/llm/answer", {"id": job["id"], "result": answer(job["request"])})
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def test_announce_writes_port_and_token_for_the_session_and_close_removes_it(self):
        self.channel.announce("abc-123")
        self.channel.announce("../escape")
        path = channels_folder() / "abc-123.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"port": self.channel.port, "token": self.channel.token})
        self.assertEqual([p.name for p in channels_folder().iterdir()], ["abc-123.json"])
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.channel.close()
        self.assertFalse(path.exists())

    def test_refuses_wrong_token_host_or_a_browser(self):
        self.channel.route("ping", lambda body: {"pong": True})
        self.assertEqual(self.request("POST", "/panel/ping", {}), (200, {"pong": True}))
        self.assertEqual(self.request("POST", "/panel/ping", {}, token="nope")[0], 403)
        self.assertEqual(self.request("POST", "/panel/ping", {}, host="evil.example")[0], 403)
        self.assertEqual(self.request("POST", "/panel/ping", {}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.request("POST", "/panel/nope", {})[0], 404)

    def test_no_plugin_fails_at_once(self):
        with self.assertRaises(ChannelError):
            self.channel.ask({"prompt": "p"}, 5)

    def test_empty_poll_answers_no_content_and_marks_the_plugin_alive(self):
        self.assertEqual(self.request("GET", "/llm/job"), (204, None))
        self.assertTrue(self.channel.alive())

    def test_session_model_round_trip(self):
        self.request("GET", "/llm/job")  # The plugin has been polling.
        session.attach(self.channel)
        self.addCleanup(session.attach, None)
        seen = []
        t = self.plugin(lambda req: seen.append(req) or {
            "isAnswered": True, "text": '{"ok": true}', "model": "claude-haiku-5-5",
            "usage": {"input_tokens": 12, "output_tokens": 3}})
        answer, usage = session.SessionLLM("haiku").structured("sys", "the prompt", SCHEMA)
        t.join(5)
        self.assertEqual(answer, {"ok": True})
        self.assertEqual((usage["input_tokens"], usage["model"]), (12, "claude-haiku-5-5"))
        self.assertEqual((seen[0]["model"], seen[0]["system"], seen[0]["prompt"], seen[0]["schema"]),
                         ("haiku", "sys", "the prompt", SCHEMA))

    def test_session_model_refusal_is_an_error(self):
        self.request("GET", "/llm/job")
        session.attach(self.channel)
        self.addCleanup(session.attach, None)
        self.plugin(lambda req: {"isAnswered": False, "reason": "refused", "usage": {}})
        with self.assertRaisesRegex(LLMError, "refused"):
            session.SessionLLM().structured("sys", "p", SCHEMA)

    def test_unanswered_call_times_out_and_a_late_answer_is_refused(self):
        self.request("GET", "/llm/job")
        with self.assertRaises(ChannelError):
            self.channel.ask({"prompt": "p"}, 0.2)
        self.assertEqual(self.request("POST", "/llm/answer", {"id": "made-up", "result": {}})[0], 400)

    def test_panel_routes_choose_a_provider_without_seeing_keys(self):
        from peekit_checkit.runtime.server import add_panel_routes
        add_panel_routes(self.channel)
        clean = {k: v for k, v in os.environ.items() if k not in ("PEEKIT_LLM_PROVIDER", "ANTHROPIC_API_KEY")}
        with patch.dict(os.environ, clean, clear=True), patch("shutil.which", return_value=None):
            status, view = self.request("POST", "/panel/settings", {})
            self.assertEqual((status, view["provider"]), (200, None))
            self.assertTrue(view["keys_file"].endswith(".env"))
            status, test = self.request("POST", "/panel/test", {})
            self.assertFalse(test["ok"])
            self.assertIn("고르지 않음", test["error"])
            status, view = self.request("POST", "/panel/save", {"provider": "anthropic", "model": "claude-sonnet-5-5"})
            self.assertEqual((view["provider"], view["providers"][1]["model"]), ("anthropic", "claude-sonnet-5-5"))
            self.assertEqual(self.request("POST", "/panel/save", {"provider": "gemini"})[0], 400)
            self.assertEqual(self.request("POST", "/panel/models", {"provider": "claude-session"})[1]["models"][0], "haiku")
            self.assertIn("키가 없어", self.request("POST", "/panel/models", {"provider": "anthropic"})[1]["error"])

    def test_a_plugin_working_on_a_job_is_alive_and_a_second_call_is_answered(self):
        self.request("GET", "/llm/job")
        taken = []
        t = threading.Thread(target=lambda: taken.append(self.request("GET", "/llm/job")[1]), daemon=True)
        t.start()
        first = threading.Thread(target=lambda: self.channel.ask({"prompt": "slow"}, 10), daemon=True)
        first.start()
        t.join(5)
        job = taken[0]
        # Long after the plugin last asked for a job, it is still working on this one.
        with patch.object(channel_module.time, "monotonic", return_value=channel_module.time.monotonic() + 60):
            self.assertTrue(self.channel.alive())
        second = self.plugin(lambda req: {"n": 2})
        self.assertEqual(self.channel.ask({"prompt": "fast"}, 5), {"n": 2})
        second.join(5)
        self.request("POST", "/llm/answer", {"id": job["id"], "result": {"n": 1}})
        first.join(5)
        self.assertEqual(self.channel.taken, {})

    def test_close_removes_only_a_file_this_process_wrote(self):
        self.channel.announce("same")
        path = channels_folder() / "same.json"
        path.write_text(json.dumps({"port": 1, "token": "another process"}), encoding="utf-8")
        self.channel.close()
        self.assertTrue(path.exists())

    def test_sweep_removes_old_files_nobody_answers_on(self):
        self.channel.announce("live")
        folder = channels_folder()
        (folder / "dead.json").write_text(json.dumps({"port": 1, "token": "t"}), encoding="utf-8")
        (folder / "broken.json").write_text("{", encoding="utf-8")
        (folder / "fresh.json").write_text(json.dumps({"port": 1, "token": "t"}), encoding="utf-8")
        later = channel_module.time.time() + channel_module.STALE + 60
        os.utime(folder / "fresh.json", (later, later))
        channel_module.sweep(now=later)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["fresh.json", "live.json"])

    def test_a_file_held_by_another_process_is_tried_again_and_a_missing_one_comes_back(self):
        from peekit_checkit.providers import config
        real = config.write_private
        refusals = [PermissionError("in use")] * 2

        def flaky(path, text):
            if refusals:
                raise refusals.pop()
            real(path, text)

        with patch.object(config, "write_private", flaky), patch.object(channel_module.time, "sleep", lambda s: None):
            self.channel.announce("held")
            path = channels_folder() / "held.json"
            self.assertTrue(path.exists())
            refusals[:] = [PermissionError("in use")] * 5
            path.unlink()
            with self.assertRaises(OSError):
                self.channel.announce("held")
        self.channel.announce("held")  # The next hook or status call writes it again.
        self.assertTrue(path.exists())

    def test_closing_wakes_a_held_job_request_and_a_waiting_call(self):
        wait = patch.object(channel_module, "POLL_WAIT", 30)
        wait.start()
        self.addCleanup(wait.stop)
        got = []
        poll = threading.Thread(target=lambda: got.append(self.request("GET", "/llm/job")[0]), daemon=True)
        poll.start()
        while not self.channel.waiting:
            threading.Event().wait(0.01)
        errors = []

        def call():
            try:
                self.channel.ask({"prompt": "p"}, 30)
            except ChannelError as err:
                errors.append(str(err))

        asking = threading.Thread(target=call, daemon=True)
        started = channel_module.time.monotonic()
        # The held request takes the job; the call then waits for an answer that never comes.
        asking.start()
        poll.join(5)
        self.assertEqual(got, [200])
        self.channel.begin_close()
        asking.join(5)
        self.assertLess(channel_module.time.monotonic() - started, 5)
        self.assertEqual(len(errors), 1)
        self.assertIn("끝나는 중", errors[0])
        self.assertIsNone(self.channel.next_job())  # no wait once closing
        with self.assertRaises(ChannelError):
            self.channel.ask({"prompt": "late"}, 30)

    def test_server_status_names_the_session_scope_and_survives_a_channel_failure(self):
        import asyncio
        from peekit_checkit.runtime.drafts import DraftWorkspace
        from peekit_checkit.runtime.server import create_server
        from peekit_checkit.runtime.state import SessionMarks

        root = Path(self.tmp.name) / "project"
        root.mkdir()

        class Drafts(DraftWorkspace):
            def resume(self):
                return []  # nothing pending

            def list(self):
                return [{"posting": "공고.json"}]

            def review(self, posting, *a, **k):
                return {"posting": posting, "revision": 1, "verdict": "REPLAN", "reasons": ["마감이 바뀌었어요"]}

        def call(server, name, args):
            out = asyncio.run(server.call_tool(name, args))
            return json.loads(out.content[0].text)

        from peekit_checkit.providers.config import SettingsError

        server = create_server(Drafts(root), self.channel, marks=SessionMarks(), session="s1")
        status = call(server, "peekit_status", {})
        self.assertEqual((status["contract"], status["modeScope"]), (1, "session"))
        # The draft verdict is gone once the conversation changes.
        call(server, "peekit_set_mode", {"on": True})
        self.assertEqual(call(server, "peekit_check", {"posting": "공고.json"})["verdict"], "REPLAN")
        self.assertEqual(call(server, "peekit_status", {})["verdict"]["code"], "REPLAN")
        hook = {"hook_event_name": "PostToolUse", "cwd": str(root), "tool_name": "Read", "tool_input": {},
                "tool_response": {}}
        # A PreToolUse check still denies a blocked edit even when channel.announce raises OSError or SettingsError.
        target = root / "x.md"
        target.write_text("before", encoding="utf-8")
        call(server, "peekit_hook", {**hook, "session_id": "s1", "tool_input": {"file_path": str(target)},
                                     "tool_response": {"type": "text", "file": {"content": "before", "startLine": 1,
                                                                                "numLines": 1, "totalLines": 1}}})
        target.write_text("changed externally", encoding="utf-8")
        with patch.object(self.channel, "announce", side_effect=PermissionError("in use")):
            call(server, "peekit_hook", {**hook, "session_id": "s1"})
            self.assertEqual(call(server, "peekit_status", {})["verdict"]["code"], "REPLAN")
        with patch.object(self.channel, "announce", side_effect=SettingsError("symlink")):
            denied = call(server, "peekit_hook", {**hook, "hook_event_name": "PreToolUse", "session_id": "s1",
                                                  "tool_name": "Edit", "tool_input": {"file_path": str(target)},
                                                  "tool_use_id": "c0"})
            self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"], "deny")
        # A conversation switch clears the verdict.
        call(server, "peekit_hook", {**hook, "session_id": "s2"})
        self.assertIsNone(call(server, "peekit_status", {})["verdict"])
        call(server, "peekit_check", {"posting": "공고.json"})  # a verdict made after the switch shows
        self.assertEqual(call(server, "peekit_status", {})["verdict"]["code"], "REPLAN")
        # A successful edit clears both the file verdict and any older draft verdict.
        from fake_llm import FakeLLM, spec, value
        src = root / "cfg.json"
        src.write_text('{"n": 1}', encoding="utf-8")
        other_target = root / "y.md"
        other_target.write_text("1", encoding="utf-8")
        drafts = Drafts(root, llm=FakeLLM(spec(bindings=[value("n", "cfg.json", "/n")])))
        s_edit = create_server(drafts, self.channel, marks=SessionMarks(), session="s-edit")
        call(s_edit, "peekit_set_mode", {"on": True})
        call(s_edit, "peekit_check", {"posting": "공고.json"})  # sets an earlier draft verdict (REPLAN)
        self.assertEqual(call(s_edit, "peekit_status", {})["verdict"]["code"], "REPLAN")
        for p, text in ((src, '{"n": 1}'), (other_target, "1")):
            call(s_edit, "peekit_hook", {**hook, "session_id": "s-edit", "tool_input": {"file_path": str(p)},
                                         "tool_response": {"type": "text", "file": {"content": text, "startLine": 1,
                                                                                    "numLines": 1, "totalLines": 1}}})
        call(s_edit, "peekit_save_plan", {"target": "y.md", "action": "update", "sources": ["cfg.json"],
                                          "values": {"n": 1}, "request": "update y.md", "session": "s-edit"})
        src.write_text('{"n": 2}', encoding="utf-8")
        denied2 = call(s_edit, "peekit_hook", {**hook, "hook_event_name": "PreToolUse", "session_id": "s-edit",
                                               "tool_name": "Edit", "tool_input": {"file_path": str(other_target)},
                                               "tool_use_id": "c1"})
        self.assertEqual(denied2["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(call(s_edit, "peekit_status", {})["verdict"]["code"], "REFRESH")
        # Re-read source and update plan so edit succeeds; neither REFRESH nor the earlier draft REPLAN shows.
        call(s_edit, "peekit_hook", {**hook, "session_id": "s-edit", "tool_input": {"file_path": str(src)},
                                     "tool_response": {"type": "text", "file": {"content": '{"n": 2}', "startLine": 1,
                                                                                "numLines": 1, "totalLines": 1}}})
        call(s_edit, "peekit_save_plan", {"target": "y.md", "action": "update", "sources": ["cfg.json"],
                                          "values": {"n": 2}, "request": "update y.md", "revision": 1, "session": "s-edit"})
        self.assertEqual(call(s_edit, "peekit_hook", {**hook, "hook_event_name": "PreToolUse", "session_id": "s-edit",
                                                      "tool_name": "Write", "tool_input": {"file_path": str(other_target)},
                                                      "tool_use_id": "c2"}), {})
        other_target.write_text("2", encoding="utf-8")
        call(s_edit, "peekit_hook", {**hook, "hook_event_name": "PostToolUse", "session_id": "s-edit",
                                     "tool_name": "Write", "tool_input": {"file_path": str(other_target)},
                                     "tool_response": {"content": "2"}, "tool_use_id": "c2"})
        self.assertIsNone(call(s_edit, "peekit_status", {})["verdict"])

        # A check with nothing pending and no open draft clears an earlier draft verdict.
        class Unsaved(Drafts):
            def review(self, posting, *a, **k):
                return {**super().review(posting), "revision": 0}

        empty_root = Path(self.tmp.name) / "empty"
        empty_root.mkdir()
        other = create_server(Unsaved(empty_root), None, marks=SessionMarks(), session="s3")
        call(other, "peekit_set_mode", {"on": True})
        call(other, "peekit_check", {"posting": "공고.json"})
        self.assertEqual(call(other, "peekit_status", {})["verdict"]["code"], "REPLAN")
        self.assertEqual(call(other, "peekit_action", {"id": "check"})["message"], "이 폴더에 저장한 다음 행동이 없어요.")
        self.assertIsNone(call(other, "peekit_status", {})["verdict"])

    def test_server_reports_the_package_version(self):
        from importlib import metadata
        from peekit_checkit.runtime.server import package_version
        self.assertEqual(package_version(), metadata.version("peekit-checkit"))

    def test_session_model_outside_a_session(self):
        session.attach(None)
        with self.assertRaisesRegex(LLMError, "Claude Code 세션"):
            session.SessionLLM().structured("sys", "p", SCHEMA)


if __name__ == "__main__":
    unittest.main()
