"""Subscription CLIs run non-interactively: Claude Code (claude -p), Codex (codex exec), Antigravity (agy -p).

They use the login the person already made in that CLI; PeekIt asks for no key. Each run:
  - starts in an empty temporary folder, so no workspace settings, rules or instructions are read
  - turns off what the CLI lets us turn off (plugins, hooks, MCP servers, user config, slash commands)
  - carries PEEKIT_INNER=1, so a PeekIt reached from inside that CLI refuses to call a model again
  - passes the prompt on stdin, never on the command line
  - constrains the answer to the JSON schema
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from ..core.llm import USAGE_KEYS, LLMError

TIMEOUT = 300
INNER = "PEEKIT_INNER"


def _usage(model: str, started: float, **counts) -> dict:
    out = {k: max(0, int(counts.get(k) or 0)) for k in USAGE_KEYS}
    out.update(model=model, ms=round((time.time() - started) * 1000))
    return out


def _tail(text: str, n: int = 400) -> str:
    text = (text or "").strip()
    return text[-n:] if text else ""


def _kill_tree(proc: subprocess.Popen):
    """End the CLI and every process it started, without a job object. A grandchild left running would keep the
    pipes open. On Windows taskkill gets 3 seconds, so a timed-out call still returns within 5 (FR-026)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=3)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


# CLI processes this server started and has not finished with, each with its Windows job object handle (None
# without one). Whoever pops an entry under _lock owns it: only that thread ends the tree and closes the handle.
_running: dict[subprocess.Popen, int | None] = {}
_lock = threading.Lock()
_closing = False  # the server is ending: no new CLI call starts


def _kernel():
    """kernel32 with the job object calls typed. Windows only."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    return k


def _new_job(proc: subprocess.Popen) -> int | None:
    """Windows: a job object of this call only, ending every process in it when its handle closes, however this
    server ends (state-machine.md E9). The CLI joins right after it starts; what it starts joins too. The handle is
    not inherited. Returns None when the job cannot be made or joined; then taskkill ends the tree."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Counters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ("r", "w", "o", "rb", "wb", "ob")]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Counters),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k = _kernel()
        job = k.CreateJobObjectW(None, None)
        if not job:
            return None
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
                and k.AssignProcessToJobObject(job, int(proc._handle))):
            return job
        k.CloseHandle(job)
        return None
    except (OSError, AttributeError, ValueError):
        return None


def _end(proc: subprocess.Popen, job: int | None):
    """End one CLI tree. Only the owner of the popped entry calls this, so the handle closes once."""
    if job:
        k = _kernel()
        k.TerminateJobObject(job, 1)
        k.CloseHandle(job)
        try:
            proc.kill()
        except OSError:
            pass
    else:
        _kill_tree(proc)


def _take(proc: subprocess.Popen) -> tuple[bool, int | None]:
    """Pop proc's entry. True when this caller now owns the tree; False when shutdown() took it."""
    with _lock:
        if proc not in _running:
            return False, None
        return True, _running.pop(proc)


def shutdown():
    """The server is ending: refuse new CLI calls and end every CLI process tree still running."""
    global _closing
    with _lock:
        _closing = True
        entries = list(_running.items())
        _running.clear()
    for proc, job in entries:
        _end(proc, job)


def run_tree(args: list[str], *, input: str, cwd: str, env: dict, timeout: float) -> subprocess.CompletedProcess:
    """subprocess.run, except that a timeout ends the whole process tree and returns within a few seconds,
    and the tree ends with this server."""
    with _lock:
        if _closing:
            raise OSError("피킷 프로세스가 끝나는 중")
    extra = {} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", cwd=cwd, env=env, **extra)
    job = _new_job(proc)
    with _lock:
        late = _closing
        if not late:
            _running[proc] = job
    if late:  # shutdown() ran while this one started
        _end(proc, job)
        try:
            proc.communicate(timeout=1)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise OSError("피킷 프로세스가 끝나는 중")
    try:
        out, err = proc.communicate(input, timeout=timeout)
    except BaseException:
        owned, job = _take(proc)
        if owned:
            _end(proc, job)
        try:
            proc.communicate(timeout=1)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise
    owned, job = _take(proc)
    if owned and job:
        _kernel().CloseHandle(job)  # Its last grandchildren, if any, end with it.
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


class CliLLM:
    binary = ""
    label = ""

    def __init__(self, model: str = "", *, timeout: float = TIMEOUT):
        self.model = model
        self.timeout = timeout

    def path(self) -> str | None:
        return shutil.which(self.binary)

    def installed(self) -> bool:
        return self.path() is not None

    def run(self, args: list[str], stdin: str, folder: str, timeout: float | None = None) -> subprocess.CompletedProcess:
        exe = self.path()
        if exe is None:
            raise LLMError(f"{self.label}가 설치되지 않음 (PATH에서 {self.binary}를 찾지 못함)")
        env = {**os.environ, INNER: "1"}
        try:
            return run_tree([exe, *args], input=stdin, cwd=folder, env=env, timeout=timeout or self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise LLMError(f"{self.label}가 {timeout or self.timeout:.0f}초 안에 답하지 않음") from exc
        except OSError as exc:
            raise LLMError(f"{self.label}를 실행하지 못함: {exc}") from exc

    def structured(self, system: str, prompt: str, schema: dict) -> tuple[dict, dict]:
        started = time.time()
        with tempfile.TemporaryDirectory(prefix="peekit-llm-") as folder:
            return self.call(system, prompt, schema, folder, started)

    def call(self, system: str, prompt: str, schema: dict, folder: str, started: float) -> tuple[dict, dict]:
        raise NotImplementedError

    def models(self) -> list[str]:
        raise NotImplementedError


def _combined(system: str, prompt: str) -> str:
    """For CLIs without a system prompt option: the instructions first, then the material."""
    return f"{system}\n\n---\n\n{prompt}"


class ClaudeCliLLM(CliLLM):
    """claude -p in safe mode: the subscription login stays, plugins, hooks, MCP servers and tools are off."""
    binary = "claude"
    label = "Claude CLI"

    def call(self, system, prompt, schema, folder, started):
        args = ["-p", "--safe-mode", "--tools", "", "--no-session-persistence", "--disable-slash-commands",
                "--output-format", "json", "--json-schema", json.dumps(schema, ensure_ascii=False),
                "--system-prompt", system]
        if self.model:
            args += ["--model", self.model]
        done = self.run(args, prompt, folder)
        try:
            data = json.loads(done.stdout)
        except ValueError as exc:
            raise LLMError(f"Claude CLI의 답을 읽을 수 없음: {_tail(done.stderr or done.stdout)}") from exc
        u = data.get("usage") or {}
        model = next(iter(data.get("modelUsage") or {}), self.model or "claude-cli")
        usage = _usage(model, started, **{k: u.get(k) for k in USAGE_KEYS})
        if data.get("is_error") or done.returncode != 0:
            raise LLMError(f"Claude CLI 오류: {_tail(str(data.get('result') or data.get('subtype') or done.stderr))}",
                           usage)
        answer = data.get("structured_output")
        if not isinstance(answer, dict):
            raise LLMError("Claude CLI의 답에 구조화 출력이 없음", usage)
        return answer, usage

    def models(self) -> list[str]:
        # The CLI resolves these aliases to the latest model of each tier.
        return ["haiku", "sonnet", "opus", "fable"]


class CodexCliLLM(CliLLM):
    """codex exec, ephemeral, ignoring the user's config and rules, read-only sandbox, never asking."""
    binary = "codex"
    label = "Codex CLI"

    def call(self, system, prompt, schema, folder, started):
        schema_file = Path(folder) / "schema.json"
        schema_file.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
        last = Path(folder) / "answer.json"
        args = ["exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
                "-s", "read-only", "-c", 'approval_policy="never"', "--json",
                "--output-schema", str(schema_file), "-o", str(last)]
        if self.model:
            args += ["-m", self.model]
        done = self.run([*args, "-"], _combined(system, prompt), folder)
        counts = {}
        for line in done.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "turn.completed":
                u = event.get("usage") or {}
                cached = u.get("cached_input_tokens") or 0
                counts = {"input_tokens": (u.get("input_tokens") or 0) - cached, "cache_read_input_tokens": cached,
                          "cache_creation_input_tokens": u.get("cache_write_input_tokens"),
                          "output_tokens": u.get("output_tokens")}
        usage = _usage(self.model or "codex-cli", started, **counts)
        if done.returncode != 0 or not last.is_file():
            raise LLMError(f"Codex CLI 오류: {_tail(done.stderr) or f'종료 코드 {done.returncode}'}", usage)
        try:
            answer = json.loads(last.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise LLMError(f"Codex CLI의 답을 JSON으로 읽을 수 없음: {exc}", usage) from exc
        if not isinstance(answer, dict):
            raise LLMError("Codex CLI의 답이 객체가 아님", usage)
        return answer, usage

    def models(self) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="peekit-llm-") as folder:
            done = self.run(["debug", "models"], "", folder, timeout=30)
        try:
            data = json.loads(done.stdout)
            return [m["slug"] for m in data["models"] if m.get("visibility", "list") == "list"]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError(f"Codex CLI의 모델 목록을 읽을 수 없음: {_tail(done.stderr or done.stdout)}") from exc


class AgyCliLLM(CliLLM):
    """agy print mode, prompt as one stream-json message on stdin, slash commands off."""
    binary = "agy"
    label = "Antigravity CLI"

    def call(self, system, prompt, schema, folder, started):
        schema_file = Path(folder) / "schema.json"
        schema_file.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
        args = ["--disable-slash-commands", "--input-format", "stream-json", "--output-format", "stream-json",
                "--print-timeout", f"{int(self.timeout)}s", "--json-schema", str(schema_file)]
        if self.model:
            args += ["--model", self.model]
        message = json.dumps({"event": "user", "message": {"content": _combined(system, prompt)}}, ensure_ascii=False)
        done = self.run([*args, "-p", ""], message + "\n", folder, timeout=self.timeout + 15)
        result = None
        for line in done.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("event") == "result":
                result = event.get("result") or {}
        if result is None:
            raise LLMError(f"Antigravity CLI가 결과를 주지 않음: {_tail(done.stderr or done.stdout)}")
        u = result.get("usage") or {}
        cached = u.get("cache_read_tokens") or 0
        usage = _usage(self.model or "agy-cli", started, input_tokens=(u.get("input_tokens") or 0) - cached,
                       cache_read_input_tokens=cached, output_tokens=u.get("output_tokens"))
        if result.get("status") != "SUCCESS":
            raise LLMError(f"Antigravity CLI 오류: {_tail(str(result.get('error') or result.get('status')))}", usage)
        answer = result.get("structured_output")
        if not isinstance(answer, dict):
            raise LLMError("Antigravity CLI의 답에 구조화 출력이 없음", usage)
        return answer, usage

    def models(self) -> list[str]:
        with tempfile.TemporaryDirectory(prefix="peekit-llm-") as folder:
            done = self.run(["models"], "", folder, timeout=60)
        names = [line.split("\t", 1)[0].strip() for line in done.stdout.splitlines() if "\t" in line]
        if done.returncode != 0 or not names:
            raise LLMError(f"Antigravity CLI의 모델 목록을 읽을 수 없음: {_tail(done.stderr or done.stdout)}")
        return names
