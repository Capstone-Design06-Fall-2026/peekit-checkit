import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from peekit_checkit import providers
from peekit_checkit.core.llm import LLMError
from peekit_checkit.providers import config
from peekit_checkit.providers.api import AnthropicLLM, OpenAICompatibleLLM
from peekit_checkit.providers import cli as cli_module
from peekit_checkit.providers.cli import AgyCliLLM, ClaudeCliLLM, CliLLM, CodexCliLLM, shutdown

SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"],
          "additionalProperties": False}
CLEARED = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY",
           "PEEKIT_LLM_PROVIDER", "PEEKIT_LLM_MODEL", "PEEKIT_LLM_BASE_URL", "PEEKIT_INNER")


class Sandbox(unittest.TestCase):
    """Each test gets its own user state folder and no keys or provider settings from the real environment."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {k: v for k, v in os.environ.items() if k not in CLEARED}
        env.update(XDG_STATE_HOME=self.tmp.name, LOCALAPPDATA=self.tmp.name)
        sandbox = patch.dict(os.environ, env, clear=True)
        sandbox.start()
        self.addCleanup(sandbox.stop)


class SettingsTest(Sandbox):
    def test_nothing_chosen_blocks(self):
        settings = config.load()
        self.assertEqual((settings.provider, settings.origin), (None, "none"))
        os.environ["ANTHROPIC_API_KEY"] = "env-key"  # A key alone does not choose a provider.
        with self.assertRaisesRegex(LLMError, "아직 고르지 않음"):
            providers.ConfiguredLLM().structured("s", "p", SCHEMA)
        self.assertIsNone(providers.describe()["provider"])

    def test_environment_chooses_when_no_file(self):
        os.environ.update(PEEKIT_LLM_PROVIDER="claude-cli", PEEKIT_LLM_MODEL="sonnet")
        settings = config.load()
        self.assertEqual((settings.provider, settings.model(), settings.origin), ("claude-cli", "sonnet", "env"))
        os.environ["PEEKIT_LLM_PROVIDER"] = "nope"
        with self.assertRaises(config.SettingsError):
            config.load()

    def test_saved_file_wins_and_each_provider_remembers_its_model(self):
        os.environ["PEEKIT_LLM_PROVIDER"] = "codex-cli"
        config.save("openai", model="gpt-x", base_url="https://openrouter.example/api/v1")
        config.save("claude-cli", model="opus")
        settings = config.save("openai")
        self.assertEqual(settings.origin, "file")
        self.assertEqual((settings.provider, settings.model(), settings.base_url()),
                         ("openai", "gpt-x", "https://openrouter.example/api/v1"))
        self.assertEqual(settings.model("claude-cli"), "opus")
        settings = config.save("openai", base_url="")
        self.assertEqual(settings.base_url(), "")

    def test_settings_file_is_private(self):
        config.save("claude-session")
        if os.name != "nt":
            self.assertEqual(config.settings_file().stat().st_mode & 0o777, 0o600)
        self.assertIsInstance(providers.ConfiguredLLM().current(), providers.SessionLLM)

    def test_broken_file_blocks_instead_of_choosing_another_provider(self):
        config.settings_file().parent.mkdir(parents=True, exist_ok=True)
        config.settings_file().write_text("{broken", encoding="utf-8")
        with self.assertRaises(LLMError):
            providers.ConfiguredLLM().structured("s", "p", SCHEMA)
        self.assertIn("llm.json", providers.describe()["error"])

    def test_unknown_provider_is_refused(self):
        with self.assertRaises(config.SettingsError):
            config.save("gemini")


class KeyTest(Sandbox):
    def write_keys(self, text):
        config.keys_file().parent.mkdir(parents=True, exist_ok=True)
        config.keys_file().write_text(text, encoding="utf-8")

    def test_user_state_env_file_then_environment(self):
        self.assertEqual(config.find_key("openai"), ("", ""))
        os.environ["OPENAI_API_KEY"] = "env-key"
        self.assertEqual(config.find_key("openai"), ("env-key", "env"))
        self.write_keys('# keys\nexport OPENAI_API_KEY="file-key"\nOTHER=x\n')
        self.assertEqual(config.find_key("openai"), ("file-key", "file"))
        self.assertEqual(config.find_key("anthropic"), ("", ""))

    def test_workspace_env_file_is_not_read(self):
        with tempfile.TemporaryDirectory() as work:
            Path(work, ".env").write_text("ANTHROPIC_API_KEY=workspace-key\n", encoding="utf-8")
            with patch("os.getcwd", return_value=work):
                self.assertEqual(config.find_key("anthropic"), ("", ""))

    def test_key_is_used_but_never_shown(self):
        self.write_keys("ANTHROPIC_API_KEY=sk-secret-value\n")
        config.save("anthropic")
        llm = providers.ConfiguredLLM().current()
        self.assertEqual((llm.api_key, llm.model), ("sk-secret-value", "claude-haiku-5-5"))
        shown = json.dumps(providers.describe())
        self.assertNotIn("sk-secret-value", shown)
        self.assertIn('"key": "file"', shown)

    def test_api_without_key_fails_the_call(self):
        for provider in ("anthropic", "openai"):
            config.save(provider, model="m")
            with self.assertRaisesRegex(LLMError, r"\.env"):
                providers.ConfiguredLLM().structured("s", "p", SCHEMA)


class GuardTest(Sandbox):
    def test_no_internal_model_inside_a_cli_peekit_started(self):
        config.save("claude-cli")
        os.environ["PEEKIT_INNER"] = "1"
        with self.assertRaises(LLMError):
            providers.ConfiguredLLM().structured("s", "p", SCHEMA)

    def test_describe_lists_every_provider(self):
        with patch("shutil.which", return_value=None):
            view = providers.describe()
        self.assertEqual([p["id"] for p in view["providers"]], list(config.PROVIDERS))
        self.assertEqual(view["providers"][0]["kind"], "session")
        self.assertFalse(next(p for p in view["providers"] if p["id"] == "agy-cli")["installed"])


class ApiTest(unittest.TestCase):
    def test_anthropic_answer_and_usage(self):
        usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0, cache_read_input_tokens=2)
        response = SimpleNamespace(stop_reason="end_turn", model="claude-haiku-5-5", usage=usage,
                                   content=[SimpleNamespace(type="text", text='{"answer": "hi"}')])
        calls = []
        client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: calls.append(kw) or response))
        answer, used = AnthropicLLM(client=client).structured("sys", "prompt", SCHEMA)
        self.assertEqual(answer, {"answer": "hi"})
        self.assertEqual((used["input_tokens"], used["cache_read_input_tokens"], used["model"]), (10, 2, "claude-haiku-5-5"))
        self.assertEqual(calls[0]["output_config"]["format"]["schema"], SCHEMA)

    def test_openai_compatible_answer_usage_and_strict_schema(self):
        message = SimpleNamespace(content='{"answer": "hi"}', refusal=None)
        usage = SimpleNamespace(prompt_tokens=30, completion_tokens=4,
                                prompt_tokens_details=SimpleNamespace(cached_tokens=10))
        response = SimpleNamespace(model="m", usage=usage, choices=[SimpleNamespace(message=message, finish_reason="stop")])
        calls = []
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: calls.append(kw) or response)))
        answer, used = OpenAICompatibleLLM("m", client=client).structured("sys", "prompt", SCHEMA)
        self.assertEqual(answer, {"answer": "hi"})
        self.assertEqual((used["input_tokens"], used["cache_read_input_tokens"], used["output_tokens"]), (20, 10, 4))
        fmt = calls[0]["response_format"]
        self.assertEqual((fmt["type"], fmt["json_schema"]["strict"], fmt["json_schema"]["schema"]), ("json_schema", True, SCHEMA))
        self.assertEqual(calls[0]["messages"][0], {"role": "system", "content": "sys"})

    def test_openai_compatible_truncated_answer_is_an_error(self):
        message = SimpleNamespace(content='{"ans', refusal=None)
        response = SimpleNamespace(model="m", usage=None, choices=[SimpleNamespace(message=message, finish_reason="length")])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: response)))
        with self.assertRaises(LLMError):
            OpenAICompatibleLLM("m", client=client).structured("sys", "prompt", SCHEMA)


class FakeCli:
    """Stands in for run_tree: records the call and answers like the CLI would."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        out = self.answer(args, kw)
        return subprocess.CompletedProcess(args, 0, out, "")


class CliTest(unittest.TestCase):
    def setUp(self):
        which = patch("shutil.which", side_effect=lambda name: f"/bin/{name}")
        which.start()
        self.addCleanup(which.stop)
        env = patch.dict(os.environ, {"PEEKIT_INNER": ""})
        env.start()
        self.addCleanup(env.stop)

    def check_run(self, fake, prompt):
        args, kw = fake.calls[0]
        self.assertNotIn(prompt, " ".join(args))  # The prompt goes on stdin.
        self.assertIn(prompt, kw["input"])
        self.assertEqual(kw["env"]["PEEKIT_INNER"], "1")
        self.assertIn("peekit-llm-", kw["cwd"])  # An empty folder, not the workspace.
        return args

    def test_claude_cli(self):
        fake = FakeCli(lambda a, kw: json.dumps({
            "is_error": False, "structured_output": {"answer": "hi"}, "modelUsage": {"claude-haiku-5-5": {}},
            "usage": {"input_tokens": 2, "output_tokens": 9, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 0}}))
        with patch("peekit_checkit.providers.cli.run_tree", fake):
            answer, used = ClaudeCliLLM("haiku").structured("sys", "the prompt", SCHEMA)
        self.assertEqual((answer, used["model"], used["cache_creation_input_tokens"]), ({"answer": "hi"}, "claude-haiku-5-5", 100))
        args = self.check_run(fake, "the prompt")
        for flag in ("--safe-mode", "--no-session-persistence", "--json-schema", "--system-prompt"):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("--model") + 1], "haiku")

    def test_claude_cli_error(self):
        fake = FakeCli(lambda a, kw: json.dumps({"is_error": True, "result": "Not logged in", "usage": {}}))
        with patch("peekit_checkit.providers.cli.run_tree", fake), self.assertRaisesRegex(LLMError, "Not logged in"):
            ClaudeCliLLM("haiku").structured("sys", "p", SCHEMA)

    def test_codex_cli(self):
        def answer(args, kw):
            Path(args[args.index("-o") + 1]).write_text('{"answer": "hi"}', encoding="utf-8")
            schema = json.loads(Path(args[args.index("--output-schema") + 1]).read_text(encoding="utf-8"))
            self.assertEqual(schema, SCHEMA)
            return "\n".join([json.dumps({"type": "turn.started"}), json.dumps({"type": "turn.completed", "usage": {
                "input_tokens": 20000, "cached_input_tokens": 5000, "output_tokens": 15}})])
        fake = FakeCli(answer)
        with patch("peekit_checkit.providers.cli.run_tree", fake):
            result, used = CodexCliLLM("gpt-6-luna").structured("sys", "the prompt", SCHEMA)
        self.assertEqual(result, {"answer": "hi"})
        self.assertEqual((used["input_tokens"], used["cache_read_input_tokens"], used["output_tokens"]), (15000, 5000, 15))
        args = self.check_run(fake, "the prompt")
        for flag in ("--ephemeral", "--ignore-user-config", "--ignore-rules", "read-only"):
            self.assertIn(flag, args)

    def test_codex_model_list_keeps_listed_models(self):
        fake = FakeCli(lambda a, kw: json.dumps({"models": [{"slug": "a", "visibility": "list"}, {"slug": "b", "visibility": "hide"}]}))
        with patch("peekit_checkit.providers.cli.run_tree", fake):
            self.assertEqual(CodexCliLLM().models(), ["a"])

    def test_agy_cli(self):
        def answer(args, kw):
            message = json.loads(kw["input"])
            self.assertEqual(message["event"], "user")
            return "\n".join([json.dumps({"event": "init"}), json.dumps({"event": "result", "result": {
                "status": "SUCCESS", "structured_output": {"answer": "hi"},
                "usage": {"input_tokens": 13000, "output_tokens": 100, "cache_read_tokens": 9000}}})])
        fake = FakeCli(answer)
        with patch("peekit_checkit.providers.cli.run_tree", fake):
            result, used = AgyCliLLM("gemini-4-neon-low").structured("sys", "the prompt", SCHEMA)
        self.assertEqual((result, used["input_tokens"], used["cache_read_input_tokens"]), ({"answer": "hi"}, 4000, 9000))
        args = self.check_run(fake, "the prompt")
        self.assertEqual(args[-2:], ["-p", ""])

    def test_not_installed(self):
        with patch("shutil.which", return_value=None), self.assertRaisesRegex(LLMError, "설치되지 않음"):
            AgyCliLLM().structured("sys", "p", SCHEMA)

    def test_timeout(self):
        def slow(args, **kw):
            raise subprocess.TimeoutExpired(args, 1)
        with patch("peekit_checkit.providers.cli.run_tree", slow), self.assertRaises(LLMError):
            ClaudeCliLLM().structured("sys", "p", SCHEMA)


GRANDCHILD = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print(child.pid, flush=True)
open(sys.argv[1], "w").write(str(child.pid))
time.sleep(60)
"""


SERVER_CALL = """
import sys
from peekit_checkit.providers.cli import run_tree
run_tree([sys.executable, "-c", GRANDCHILD, sys.argv[1]], input="", cwd=".", env=None, timeout=60)
""".replace("GRANDCHILD", repr(GRANDCHILD))


class TreeCli(CliLLM):
    binary = sys.executable
    label = "Test CLI"


class CliTreeTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, cli_module, "_closing", False)  # shutdown() refuses calls for good

    def wait_for(self, pid_file):
        deadline = time.monotonic() + 20
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        return int(pid_file.read_text())

    def assert_ends(self, pid):
        deadline = time.monotonic() + 5
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(alive(pid))

    def test_timeout_ends_grandchildren_and_returns_soon(self):
        with tempfile.TemporaryDirectory() as folder:
            pid_file = Path(folder) / "pid"
            started = time.monotonic()
            with self.assertRaisesRegex(LLMError, "2초 안에"):
                TreeCli(timeout=2).run(["-c", GRANDCHILD, str(pid_file)], "", folder)
            self.assertLess(time.monotonic() - started, 2 + 6)
            pid = int(pid_file.read_text())
            deadline = time.monotonic() + 5
            while alive(pid) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(alive(pid))

    def test_timeout_without_a_job_object_still_returns_within_five_seconds(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(cli_module, "_new_job", lambda proc: None):
            pid_file = Path(folder) / "pid"
            started = time.monotonic()
            with self.assertRaisesRegex(LLMError, "2초 안에"):
                TreeCli(timeout=2).run(["-c", GRANDCHILD, str(pid_file)], "", folder)
            self.assertLess(time.monotonic() - started, 2 + 5)
            self.assert_ends(int(pid_file.read_text()))
        self.assertEqual(cli_module._running, {})

    @unittest.skipUnless(os.name == "nt", "Windows job object")
    def test_each_call_has_its_own_job_whose_handle_closes_exactly_once(self):
        made, closed = [], []
        real_new, real_kernel = cli_module._new_job, cli_module._kernel

        def new_job(proc):
            job = real_new(proc)
            made.append(job)
            return job

        class Kernel:
            def __init__(self):
                self.k = real_kernel()

            def __getattr__(self, name):
                return getattr(self.k, name)

            def CloseHandle(self, handle):
                closed.append(handle)
                return self.k.CloseHandle(handle)

        with tempfile.TemporaryDirectory() as folder, patch.object(cli_module, "_new_job", new_job),                 patch.object(cli_module, "_kernel", Kernel):
            TreeCli(timeout=30).run(["-c", "print(1)"], "", folder)  # ends by itself
            with self.assertRaises(LLMError):
                TreeCli(timeout=1).run(["-c", "import time; time.sleep(30)"], "", folder)  # times out
            # Shutdown and the call's own cleanup race for the same entry: one of them owns it.
            pid_file = Path(folder) / "pid"
            def call():
                try:
                    TreeCli(timeout=60).run(["-c", GRANDCHILD, str(pid_file)], "", folder)
                except LLMError:
                    pass

            worker = threading.Thread(target=call)
            worker.start()
            pid = self.wait_for(pid_file)
            shutdown()
            worker.join(10)
            self.assert_ends(pid)
        self.assertEqual(len(made), 3)
        self.assertTrue(all(made))
        self.assertEqual(sorted(closed), sorted(made))  # each job's handle closed once, none twice
        self.assertEqual(cli_module._running, {})

    def test_shutdown_ends_running_trees_and_refuses_new_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            pid_file = Path(folder) / "pid"
            errors = []

            def call():
                try:
                    TreeCli(timeout=60).run(["-c", GRANDCHILD, str(pid_file)], "", folder)
                except LLMError as exc:
                    errors.append(exc)

            worker = threading.Thread(target=call)
            worker.start()
            deadline = time.monotonic() + 20
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.1)
            pid = int(pid_file.read_text())
            shutdown()
            worker.join(10)
            self.assertFalse(worker.is_alive())
            self.assert_ends(pid)
            # While the server ends, no new CLI call starts.
            with self.assertRaisesRegex(LLMError, "끝나는 중"):
                TreeCli(timeout=60).run(["-c", "print(1)"], "", folder)

    @unittest.skipUnless(os.name == "nt", "Windows job object")
    def test_trees_end_with_a_killed_server_on_windows(self):
        with tempfile.TemporaryDirectory() as folder:
            pid_file = Path(folder) / "pid"
            server = subprocess.Popen([sys.executable, "-c", SERVER_CALL, str(pid_file)])
            deadline = time.monotonic() + 20
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.1)
            pid = int(pid_file.read_text())
            server.kill()  # TerminateProcess: no cleanup code runs in the server
            server.wait(10)
            deadline = time.monotonic() + 5
            while alive(pid) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(alive(pid))



def alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # A killed child of an ended parent may linger as a zombie until reaped.
        state = Path(f"/proc/{pid}/stat").read_text().split()[2]
        return state != "Z"
    except OSError:
        return True


if __name__ == "__main__":
    unittest.main()
