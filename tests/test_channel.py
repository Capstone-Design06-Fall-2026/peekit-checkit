import http.client
import json
import os
import tempfile
import threading
import unittest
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

    def test_session_model_outside_a_session(self):
        session.attach(None)
        with self.assertRaisesRegex(LLMError, "Claude Code 세션"):
            session.SessionLLM().structured("sys", "p", SCHEMA)


if __name__ == "__main__":
    unittest.main()
