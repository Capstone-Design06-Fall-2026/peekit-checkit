"""가짜 검증 서버: 피킷 UI를 시험하려고 만든 PeekIt MCP 서버 (stdio).

진짜 판정은 하지 않는다. CONTRACT.md 약속 1번의 도구 네 개를 그대로 지키면서,
연습하기 버튼으로 KEEP / REFRESH / REPLAN / BLOCK 장면을 바꿔 보게 해 준다.
진짜 검증 서버로 바꿀 때는 plugin.json의 peekit 서버만 그 서버로 바꾸면 된다.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer

CONTRACT = 1
KST = timezone(timedelta(hours=9))

INSTRUCTIONS = ("Fake PeekIt core for testing the peekit UI shell. It makes no real decisions. "
                "Do not call these tools unless the user asks you to.")

SCENES: dict[str, dict[str, Any]] = {
    "keep": {"code": "KEEP", "title": "그대로 해도 돼요",
             "line": "계획에 쓰인 정보가 그대로예요. 이대로 진행할게요.",
             "details": ["바뀐 정보 0개", "다시 계획 0번"], "counts": {"changed": 0, "used": 0}},
    "refresh": {"code": "REFRESH", "title": "값만 새로 읽었어요",
                "line": "바뀐 값 하나만 고쳐서 바로 진행할게요.",
                "details": ["바뀐 정보 12개 중 계획에 쓰인 3개 확인", "다시 계획 0번"], "counts": {"changed": 12, "used": 3}},
    "replan": {"code": "REPLAN", "title": "일부만 다시 짤게요",
               "line": "계획에 쓰인 조건 하나가 바뀌었어요. 그 부분만 다시 짤게요.",
               "details": ["바뀐 정보 12개 중 계획에 쓰인 3개 확인", "다시 계획 일부"], "counts": {"changed": 12, "used": 3}},
    "block": {"code": "BLOCK", "title": "멈췄어요",
              "line": "이대로 실행하면 안 될 것 같아요. 확인해 주실 때까지 기다릴게요.",
              "details": ["바뀐 정보 12개 중 계획에 쓰인 3개 확인", "실행 멈춤"], "counts": {"changed": 12, "used": 3}},
}

# 아낀 토큰 (모의 실험 평균, research/travelplanner/change_rules.md):
# 한 번 확인할 때 전부 다시 읽기 평균 5,489 토큰, 피킷 확인 메시지 평균 98 토큰
FULL_TOKENS = 5489
PEEK_TOKENS = 98
USD_PER_TOKEN = 4 / 1_000_000  # Claude Opus 5.5 입력 단가 $4 / 100만 토큰

ACTIONS = [{"id": "check", "label": "지금 확인하기", "style": "primary"}]


def now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


class FakeCore:
    def __init__(self) -> None:
        self.mode = "off"
        self.verdict: Optional[dict[str, Any]] = None
        self.counts: dict[str, int] = {}
        self.history: list[dict[str, str]] = []
        self.message: Optional[str] = None
        self.checks = 0  # 판정이 나온 확인 횟수

    def view(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "contract": CONTRACT,
            "modeScope": "session",
            "name": "가짜 검증 서버 (연습용)",
            "mode": self.mode,
            "verdict": self.verdict,
            "counts": self.counts,
            "savings": self.savings(),
            "actions": ACTIONS if self.mode != "off" else [],
            "history": self.history[-8:],
            "practice": True,
        }
        if self.message:                     # 한 번만 알린다
            out["message"] = self.message
            self.message = None
        return out

    def savings(self) -> dict[str, Any]:
        tokens = self.checks * (FULL_TOKENS - PEEK_TOKENS)
        return {"tokens": tokens, "full": self.checks * FULL_TOKENS, "peek": self.checks * PEEK_TOKENS,
                "checks": self.checks, "usd": round(tokens * USD_PER_TOKEN, 6),
                "label": "모의 실험 평균 기준", "basis": "Opus 5.5 입력 단가 기준"}

    def set_mode(self, on: bool) -> None:
        self.mode = "watching" if on else "off"
        self.verdict = None
        self.counts = {}

    def scene(self, name: str) -> None:
        if name == "clear":
            self.verdict, self.counts = None, {}
            if self.mode == "checking":
                self.mode = "watching"
            return
        if self.mode == "off":
            self.mode = "watching"
        if name == "checking":
            self.mode, self.verdict, self.counts = "checking", None, {}
            return
        if name not in SCENES:
            raise ValueError(f"모르는 장면: {name}")
        s = SCENES[name]
        self.mode = "watching"
        self.verdict = {"code": s["code"], "title": s["title"], "line": s["line"], "details": list(s["details"]),
                        "at": now()}
        self.counts = dict(s["counts"])
        self.history.append({"code": s["code"], "line": s["title"], "at": self.verdict["at"]})
        self.checks += 1

    def action(self, action_id: str) -> Optional[str]:
        """검증 서버 전용 메뉴. 지금 확인하기는 확인 중을 거쳐 판정이 나오도록 다음 장면 이름을 돌려준다."""
        if action_id == "check":
            self.scene("checking")
            self.message = "바뀐 것이 있는지 확인할게요"
            return "refresh"
        raise ValueError(f"모르는 메뉴: {action_id}")


core = FakeCore()
mcp = MCPServer(name="peekit", title="PeekIt 가짜 검증 서버", instructions=INSTRUCTIONS, version="0.1.0",
                log_level="WARNING")


def dump() -> str:
    return json.dumps(core.view(), ensure_ascii=False)


@mcp.tool(name="peekit_status", description="PeekIt UI contract 1: current PeekIt state as JSON.",
          structured_output=False)
async def peekit_status() -> str:
    return dump()


@mcp.tool(name="peekit_set_mode", description="PeekIt UI contract 1: turn watching on or off.",
          structured_output=False)
async def peekit_set_mode(on: bool) -> str:
    core.set_mode(on)
    return dump()


@mcp.tool(name="peekit_action", description="PeekIt UI contract 1: run a core-specific menu action by id.",
          structured_output=False)
async def peekit_action(id: str) -> str:  # noqa: A002 (약속의 인자 이름)
    follow = core.action(id)
    if follow:
        asyncio.get_running_loop().call_later(2.0, core.scene, follow)
    return dump()


@mcp.tool(name="peekit_practice",
          description="Fake core only: switch the scene (keep, refresh, replan, block, checking, clear).",
          structured_output=False)
async def peekit_practice(scene: str) -> str:
    core.scene(scene)
    return dump()


if __name__ == "__main__":
    mcp.run("stdio")
