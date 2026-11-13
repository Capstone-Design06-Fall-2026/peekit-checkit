"""가짜 검증 서버가 약속 1번 모양을 지키는지 확인. 실행: .venv/bin/python peekit/core/test_fake_core.py"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import fake_core as fc  # noqa: E402

KEYS = {"contract", "name", "mode", "verdict", "counts", "savings", "actions", "history", "practice"}


async def call(name: str, args: dict) -> dict:
    out = await fc.mcp.call_tool(name, args)
    blocks = out[0] if isinstance(out, tuple) else out
    if hasattr(blocks, "content"):
        blocks = blocks.content
    return json.loads("".join(b.text for b in blocks if getattr(b, "type", "") == "text"))


async def main() -> None:
    fc.core = fc.FakeCore()
    s = await call("peekit_status", {})
    assert KEYS <= set(s), set(s)
    assert s["contract"] == 1 and s["mode"] == "off" and s["verdict"] is None and s["actions"] == []

    s = await call("peekit_set_mode", {"on": True})
    assert s["mode"] == "watching" and len(s["actions"]) == 1

    for scene, code in [("keep", "KEEP"), ("refresh", "REFRESH"), ("replan", "REPLAN"), ("block", "BLOCK")]:
        s = await call("peekit_practice", {"scene": scene})
        assert s["verdict"]["code"] == code, s
        assert s["verdict"]["line"] and s["verdict"]["title"]
    assert [h["code"] for h in s["history"]] == ["KEEP", "REFRESH", "REPLAN", "BLOCK"]

    s = await call("peekit_practice", {"scene": "checking"})
    assert s["mode"] == "checking" and s["verdict"] is None

    s = await call("peekit_action", {"id": "check"})
    assert s["mode"] == "checking"
    assert s["message"] == "바뀐 것이 있는지 확인할게요"
    s = await call("peekit_status", {})
    assert "message" not in s, "알림은 한 번만"
    await asyncio.sleep(2.3)
    s = await call("peekit_status", {})
    assert s["verdict"]["code"] == "REFRESH", s

    s = await call("peekit_set_mode", {"on": False})
    assert s["mode"] == "off" and s["verdict"] is None
    print("fake core ok: 약속 1번 모양, 장면 6개, 메뉴 1개")


if __name__ == "__main__":
    asyncio.run(main())
