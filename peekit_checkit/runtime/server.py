"""UI transport for the local workspace package and its application-draft adapter."""

import atexit
import json
import os
import signal
import sqlite3
import time
from datetime import datetime
from functools import wraps
from importlib import metadata
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..core.engine import STRENGTH
from ..core.llm import LLMError
from .. import providers
from ..providers import cli as cli_model
from ..providers import config as llm_config
from ..providers import session as session_model
from . import host
from .channel import LocalChannel, sweep
from .drafts import DraftWorkspace
from .source_config import configured_registry
from .state import SessionMarks
from .workspace import Workspace


def package_version() -> str:
    try:
        return metadata.version("peekit-checkit")
    except metadata.PackageNotFoundError:
        return "0"


def text(value: dict | list) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


TITLES = {"KEEP": "저장한 근거가 그대로예요", "REFRESH": "계획에 쓰는 값이 바뀌었어요",
          "REPLAN": "다시 볼 부분이 있어요", "BLOCK": "작업을 잠시 멈췄어요"}


def create_server(workspace: DraftWorkspace, channel: LocalChannel | None = None, *,
                  marks: SessionMarks | None = None, session: str = "") -> MCPServer:
    server = MCPServer(name="peekit", title="피킷 작업 검증", version=package_version(), log_level="WARNING",
                       instructions="PeekIt checks a saved plan before its workspace edit runs (save with "
                                    "peekit_save_plan) and tool contracts before irreversible Bash or external MCP "
                                    "actions run (save with peekit_save_contract). Draft tools are for internship "
                                    "applications.")
    work = Workspace(workspace.root, registry=configured_registry(workspace.root), marks=marks)
    try:
        work.sweep_sessions()
    except (ValueError, OSError, sqlite3.Error):
        pass  # An unreadable or newer-schema DB never prevents the server from starting.
    work.join(session)
    active = None
    verdict = None
    history = []
    draft_updated = 0

    def tool(fn):
        @wraps(fn)
        def invoke(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (ValueError, OSError, sqlite3.OperationalError, LLMError) as err:
                raise ToolError(str(err)) from err
        return server.tool(structured_output=False)(invoke)

    def require_enabled():
        if not work.enabled():
            raise ValueError("피킷의 사용하기를 먼저 켜 주세요.")

    def remember(result):
        nonlocal active, verdict, draft_updated
        draft_updated = work.tick()
        active = result["posting"] if result["revision"] else None
        code = result["verdict"]
        if code is None:
            verdict = None
            return
        reasons = result["reasons"]
        at = datetime.now().astimezone().isoformat(timespec="seconds")
        explanation = reasons or ["이 공고와 저장한 작성 근거를 대조했어요."]
        verdict = {"code": code, "title": TITLES[code], "line": f"{result['posting']} · {explanation[0]}",
                   "details": explanation, "at": at}
        history.append({"code": code, "line": verdict["line"], "at": at})
        del history[:-8]

    def announce(session_id: str):
        """Tell this session's plugin where the channel is. A file error never stops a hook or the server."""
        if channel:
            try:
                channel.announce(session_id)
            except (OSError, llm_config.SettingsError):
                pass  # The next hook or status call writes it again.

    def status():
        announce(work.current_session)  # A channel file that went missing comes back.
        enabled = work.enabled()
        visible = verdict if enabled and draft_updated > work.settled else None
        recent = work.shown if enabled else None
        if recent and recent["time"] > draft_updated:
            item = recent["result"]
            code = item["verdict"]
            details = [f"{c['path']}{c.get('pointer', '')} · {c['reason']}" for c in item["changes"]]
            visible = {"code": code, "title": TITLES[code], "line": f"{item['target']} · {item['action']}",
                       "details": details or ["등록한 근거와 대상을 확인했어요."]}
        state = {"contract": 1, "modeScope": "session", "name": "피킷 작업 검증", "mode": "watching" if enabled else "off",
                 "verdict": visible, "counts": {}, "history": history, "practice": False,
                 "savings": {"tokens": None}, "actions": []}
        if enabled:
            state["actions"] = [{"id": "check", "label": "작업 근거 확인", "style": "primary"}]
        return text(state)

    # Only Claude Code's mcp_tool hooks (hooks/hooks.json) call this. A tool without "model" in its UI
    # visibility is not offered to the model.
    @server.tool(structured_output=False, meta={"ui": {"visibility": ["app"]}})
    def peekit_hook(hook_event_name: str, session_id: str, cwd: str, agent_id: str = "", prompt: str = "",
                    tool_name: str = "", tool_input: dict | None = None, tool_response: Any = None,
                    tool_use_id: str = "") -> str:
        """Answer one Claude Code hook event with its hook output (JSON)."""
        try:
            work.join(session_id)  # After /clear the session id changes; the mode and its marks follow.
            announce(session_id)  # Its plugin looks under the new id.
        except Exception:
            reason = "PeekIt 확인 필요. " + host.LOOKUP
            out = host.deny(reason) if hook_event_name == "PreToolUse" else host.context(hook_event_name, reason)
            return text(out)
        return text(host.answer(work, {
            "hook_event_name": hook_event_name, "session_id": session_id, "cwd": cwd, "agent_id": agent_id,
            "prompt": prompt, "tool_name": tool_name, "tool_input": tool_input, "tool_response": tool_response,
            "tool_use_id": tool_use_id}, workspace.llm))

    @tool
    def peekit_status(include_pending: bool = False, offset: int = 0) -> str:
        """Current UI state. With include_pending, page through saved targets and source locations as data."""
        if not include_pending:
            return status()
        require_enabled()
        if offset < 0:
            raise ValueError("offset must be non-negative.")
        plans = work.resume(adapters=(workspace,))
        page = []
        for plan in plans[offset:offset + 8]:
            page.append({"target": plan["target"], "action": plan["action"], "revision": plan["revision"],
                         "kind": plan.get("kind", "file"), "verdict": plan["verdict"],
                         "changes": [{k: c[k] for k in ("path", "pointer") if k in c} for c in plan["changes"]]})
        return text({"pending": page, "total": len(plans),
                     "previous_reads": [] if plans or offset else work.previous_reads(work.current_session)})

    @tool
    def peekit_read_source(uri: str) -> str:
        """Read an external source (https://, github://, webdav://) used as evidence for a planned file edit.
        PeekIt records the returned version for this session. Use the returned uri as the source path."""
        require_enabled()
        snap = work.registry.read(uri)
        return text({"uri": snap.uri, "version": snap.version, "content_type": snap.content_type,
                     "content": snap.data.decode("utf-8", "replace")})

    @tool
    def peekit_save_plan(target: str, action: str, sources: list[str], revision: int = 0,
                         values: dict | None = None, request: str = "", task_id: str = "", session: str = "") -> str:
        """Save the plan for the next edit to a workspace file, after reading the target (if it exists) and
        its sources. action is a short title; sources are the files or external uris you read for it; values
        are what the edit will write, by name. request is the user's request in their words (the host fills it
        when PeekIt's hooks run). PeekIt works out what the plan relies on and checks it before the edit. Pass
        the returned revision when you save the plan again. Leave session empty."""
        require_enabled()
        result = work.save_plan(workspace.llm, session=session or None, target=target, action=action,
                                sources=sources, request=request, values=values, revision=revision,
                                task_id=task_id or None)
        result.pop("usage")
        return text(result)

    @tool
    def peekit_save_contract(target: str, contracts: list[dict[str, Any]], action: str = "",
                             revision: int = 0, task_id: str = "", session: str = "") -> str:
        """Save tool contracts for an irreversible action (a Bash command like "git push" or "gh pr create",
        or an external MCP tool name). PeekIt captures each contract's baseline now and checks it right before
        the action runs. Each contract is {type: "equals"|"unchanged"|"absent", uri, pointer?, value?, match?,
        message?}. Pass the returned revision when updating contracts for the same target. Leave session empty."""
        require_enabled()
        result = work.save_contracts(target, contracts, action=action, session=session or None,
                                     revision=revision, task_id=task_id or None)
        return text(result)

    @tool
    def peekit_set_mode(on: bool) -> str:
        """Enable or disable PeekIt for this session."""
        nonlocal active, verdict
        work.set_enabled(on)
        verdict = None
        if on and active is None:
            drafts = workspace.list()
            if len(drafts) == 1:
                active = drafts[0]["posting"]
        return status()

    @tool
    def peekit_action(id: str) -> str:
        """Run the selected UI action."""
        require_enabled()
        if id != "check":
            raise ValueError("알 수 없는 메뉴입니다.")
        plans = work.resume(adapters=(workspace,))
        if plans:
            work.show(max(plans, key=lambda p: STRENGTH[p["verdict"]]))
        elif active:
            remember(workspace.review(active))
        else:
            work.settle()  # Nothing to check: an earlier verdict is not this check's answer.
            state = json.loads(status())
            state["message"] = "이 폴더에 저장한 다음 행동이 없어요."
            return text(state)
        return status()

    @tool
    def peekit_list_drafts() -> str:
        """List saved local application drafts and their revisions."""
        require_enabled()
        return text(workspace.list())

    @tool
    def peekit_open_draft(posting: str, materials: list[str] | None = None,
                          question_ids: list[str] | None = None, read_materials: list[str] | None = None) -> str:
        """Open a local draft. For a new job supply materials (all source paths, relative to the workspace).
        For selected text pass question_ids (e.g. ["q2"]) or read_materials. Only those questions, answers
        and source texts are returned. Omitting both opens the full form, answers and materials."""
        require_enabled()
        result = workspace.review(posting, materials, full=True, question_ids=question_ids, read_materials=read_materials)
        remember(result)
        return text(result)

    @tool
    def peekit_check(posting: str) -> str:
        """Check a saved job's source versions and constraints. Returns changes without repeating full materials."""
        require_enabled()
        result = workspace.review(posting)
        remember(result)
        return text(result)

    @tool
    def peekit_save_draft(posting: str, materials: list[str], evidence: str, revision: int,
                          answers: dict[str, str], request: str = "") -> str:
        """Save local draft answers keyed by q1, q2, etc. Send just edited or rechecked answers.
        Pass materials, evidence and revision from open/check, and the user's request in their words (the host
        fills it when PeekIt's hooks run). This never submits an application."""
        nonlocal active, verdict, draft_updated
        require_enabled()
        result = workspace.save(posting, materials, evidence, revision, answers, request)
        active, verdict = result["posting"], None
        draft_updated = work.tick()
        return text(result)

    if channel:
        add_panel_routes(channel)
    return server


def add_panel_routes(channel: LocalChannel):
    """The panel's model settings screen, over the local channel. Never a key's value."""
    def settings(_: dict) -> dict:
        return providers.describe()

    def models(body: dict) -> dict:
        provider = str(body.get("provider") or "")
        try:
            return {"provider": provider, "models": providers.models(provider)}
        except (LLMError, llm_config.SettingsError) as exc:
            return {"provider": provider, "models": [], "error": str(exc)}

    def save(body: dict) -> dict:
        given = {k: str(body[k]) for k in ("model", "base_url") if body.get(k) is not None}
        try:
            llm_config.save(str(body.get("provider") or ""), **given)
        except llm_config.SettingsError as exc:
            raise ValueError(str(exc)) from exc
        return providers.describe()

    def test(_: dict) -> dict:
        return providers.test()

    for name, fn in (("settings", settings), ("models", models), ("save", save), ("test", test)):
        channel.route(name, fn)


def _stop(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    root = Path(os.environ.get("PEEKIT_WORKSPACE") or os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd())
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    sweep()
    marks = SessionMarks()
    marks.sweep()
    # CLI processes end with this server: on a normal end, on a termination signal, and at interpreter exit.
    atexit.register(cli_model.shutdown)
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _stop)
    channel = LocalChannel()
    channel.start()
    session_model.attach(channel)
    try:
        try:
            channel.announce(session)
        except (OSError, llm_config.SettingsError):
            pass  # The first hook or status call writes it again.
        create_server(DraftWorkspace(root), channel, marks=marks, session=session).run("stdio")
    finally:
        channel.begin_close()  # Waiting job requests and session model calls return now.
        cli_model.shutdown()
        channel.close()


if __name__ == "__main__":
    main()
