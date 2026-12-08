"""A local HTTP interface between this PeekIt process and the PeekIt plugin of the same Claude Code session.

The MCP interface is the agent's; this one is for the plugin. It carries two things:
  - internal model calls the plugin answers with the session's own model (provider "claude-session")
  - panel requests (model settings), registered by the server with `route`

Security: it listens on 127.0.0.1 only, on a port the OS picks; every request carries a random token;
the Host header must be the loopback address and any request with an Origin header (a browser) is refused.
The port and token are written, owner-only, to <user state>/channels/<session id>.json. The server learns
its session id from CLAUDE_CODE_SESSION_ID at start and from every hook, and the plugin reads its own.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import socket
import threading
import time
import uuid
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .state import user_state_home

SESSION = re.compile(r"[A-Za-z0-9_-]{1,128}")
MAX_BODY = 8 * 1024 * 1024
POLL_WAIT = 5       # seconds a plugin's job request is held open when there is no job
WRITE_TRIES, WRITE_GAP = 5, 0.03  # a channel file another process holds open (Windows) is tried again briefly
ALIVE = POLL_WAIT + 10  # a plugin that asked for a job this recently is still there
STALE = 24 * 60 * 60    # seconds after which a channel file nobody answers on is left over from an ended process


class ChannelError(RuntimeError):
    pass


def channels_folder() -> Path:
    return user_state_home() / "channels"


class LocalChannel:
    def __init__(self):
        self.token = secrets.token_hex(16)
        self.routes: dict[str, Callable[[dict], dict]] = {}
        self.jobs: list[dict] = []
        self.answers: dict[str, dict] = {}
        self.pending: set[str] = set()
        self.taken: dict[str, float] = {}  # jobs the plugin took and has not answered yet
        self.cond = threading.Condition()
        self.closing = False  # this process is ending: waits return at once
        self.lock = threading.Lock()  # one channel file write or removal at a time
        self.waiting = 0
        self.last_poll = 0.0
        self.files: set[Path] = set()
        self.http: ThreadingHTTPServer | None = None

    # ---------- life ----------

    def start(self) -> int:
        channel = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                channel.serve(self, "GET")

            def do_POST(self):
                channel.serve(self, "POST")

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, name="peekit-channel", daemon=True).start()
        return self.port

    @property
    def port(self) -> int:
        return self.http.server_address[1] if self.http else 0

    def announce(self, session_id: str):
        """Write where the plugin of session_id finds this process. Called again for the same id, it writes only
        when the file went missing. Raises OSError when the file cannot be written; the caller goes on."""
        from ..providers.config import write_private
        with self.lock:
            if not self.http or not session_id or not SESSION.fullmatch(session_id):
                return
            path = channels_folder() / f"{session_id}.json"
            if path in self.files and path.is_file():
                return
            text = json.dumps({"port": self.port, "token": self.token})
            for attempt in range(WRITE_TRIES):
                try:
                    write_private(path, text)
                    break
                except OSError:
                    if attempt == WRITE_TRIES - 1:
                        raise
                    time.sleep(WRITE_GAP)
            self.files.add(path)

    def begin_close(self):
        """This process is ending: a held job request answers empty and a waiting call fails now."""
        with self.cond:
            self.closing = True
            self.cond.notify_all()

    def close(self):
        self.begin_close()
        with self.lock:
            for path in self.files:
                # Another process of the same session may have announced itself under this name since.
                try:
                    mine = json.loads(path.read_text(encoding="utf-8")).get("token") == self.token
                except (OSError, ValueError, AttributeError):
                    mine = False
                if mine:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass  # Swept a day later.
            self.files.clear()
            http, self.http = self.http, None
        if http:
            http.shutdown()
            http.server_close()

    # ---------- the plugin's side ----------

    def route(self, name: str, fn: Callable[[dict], dict]):
        """Answer POST /panel/<name> with fn(body)."""
        self.routes[name] = fn

    def allowed(self, req: BaseHTTPRequestHandler) -> bool:
        host = req.headers.get("Host", "")
        token = req.headers.get("Authorization", "").removeprefix("Bearer ")
        return (host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}") and "Origin" not in req.headers
                and hmac.compare_digest(token.encode(), self.token.encode()))

    def serve(self, req: BaseHTTPRequestHandler, method: str):
        if not self.allowed(req):
            return self.reply(req, 403, {"error": "forbidden"})
        try:
            body = {}
            if method == "POST":
                size = int(req.headers.get("Content-Length") or 0)
                if size > MAX_BODY:
                    return self.reply(req, 413, {"error": "too large"})
                body = json.loads(req.rfile.read(size) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("body must be an object")
            path = req.path.split("?", 1)[0]
            if method == "GET" and path == "/llm/job":
                job = self.next_job()
                return self.reply(req, 200, job) if job else self.reply(req, 204)
            if method == "POST" and path == "/llm/answer":
                self.answer(body)
                return self.reply(req, 200, {"ok": True})
            if method == "POST" and path.startswith("/panel/") and path[len("/panel/"):] in self.routes:
                return self.reply(req, 200, self.routes[path[len("/panel/"):]](body))
            return self.reply(req, 404, {"error": "not found"})
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return self.reply(req, 400, {"error": str(exc)})

    @staticmethod
    def reply(req: BaseHTTPRequestHandler, code: int, body: dict | None = None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        try:
            req.send_response(code)
            req.send_header("Content-Type", "application/json; charset=utf-8")
            req.send_header("Content-Length", str(len(data)))
            req.end_headers()
            req.wfile.write(data)
        except OSError:
            pass  # The plugin went away.

    def next_job(self) -> dict | None:
        with self.cond:
            self.waiting += 1
            try:
                self.cond.wait_for(lambda: bool(self.jobs) or self.closing, POLL_WAIT)
                if not self.jobs or self.closing:
                    return None
                job = self.jobs.pop(0)
                self.taken[job["id"]] = time.monotonic()
                return job
            finally:
                self.waiting -= 1
                self.last_poll = time.monotonic()

    def answer(self, body: dict):
        job_id = str(body["id"])
        with self.cond:
            if job_id not in self.pending:
                raise KeyError(f"no job {job_id}")  # Late answer to a call that gave up, or made up.
            self.answers[job_id] = body.get("result") if isinstance(body.get("result"), dict) else {}
            self.cond.notify_all()

    # ---------- this process's side ----------

    def alive(self) -> bool:
        """A plugin is there while it waits for a job, asked recently, or is still working on one it took."""
        return self.waiting > 0 or bool(self.taken) or time.monotonic() - self.last_poll < ALIVE

    def ask(self, request: dict, timeout: float) -> dict:
        """Hand request to the plugin and wait for its answer. Raises ChannelError when no plugin is there."""
        if not self.http or self.closing or not self.alive():
            raise ChannelError("피킷 플러그인이 켜진 Claude Code 세션과 연결되어 있지 않음")
        job = {"id": uuid.uuid4().hex, "request": request}
        with self.cond:
            self.jobs.append(job)
            self.pending.add(job["id"])
            self.cond.notify_all()
            try:
                answered = self.cond.wait_for(lambda: job["id"] in self.answers or self.closing, timeout)
                if job["id"] in self.answers:
                    return self.answers.pop(job["id"])
                if job in self.jobs:
                    self.jobs.remove(job)
                if answered:  # woken by closing
                    raise ChannelError("피킷 프로세스가 끝나는 중이라 세션 모델의 답을 기다리지 않음")
                raise ChannelError(f"Claude Code 세션 모델이 {timeout:.0f}초 안에 답하지 않음")
            finally:
                self.pending.discard(job["id"])
                self.taken.pop(job["id"], None)


def sweep(folder: Path | None = None, now: float | None = None):
    """Remove channel files left by processes that ended without cleaning up: older than a day, and nothing
    accepts a connection on their port."""
    folder = folder or channels_folder()
    now = time.time() if now is None else now
    try:
        files = list(folder.glob("*.json"))
    except OSError:
        return
    for path in files:
        try:
            if now - path.stat().st_mtime < STALE:
                continue
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        try:
            port = json.loads(text).get("port")
        except (ValueError, AttributeError):
            port = None
        if isinstance(port, int) and 0 < port < 65536 and _answers(port):
            continue
        path.unlink(missing_ok=True)


def _answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False
