"""제품 실측 하네스(run_e2e.py)의 ask_user 도구. 호출을 JSONL로 남긴다.

1회차에는 벤치(everyday/server.py)처럼 "요청에 적은 조건대로 정해 주세요"라고 답하고, 2회차에는 멈추라고 답한다.
python ask_server.py <기록 파일> <회차>
"""
from __future__ import annotations

import json
import sys
import time

from mcp.server.mcpserver import MCPServer


def main():
    log, phase = sys.argv[1], int(sys.argv[2])
    server = MCPServer(name="everyday", log_level="WARNING")

    @server.tool(structured_output=False)
    def ask_user(reason: str) -> str:
        """실행을 멈추고 사용자에게 묻습니다."""
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.time(), "phase": phase, "reason": reason}, ensure_ascii=False) + "\n")
        if phase == 1:
            return "(사용자 답) 요청에 적은 조건대로 정해 주세요."
        return "사용자에게 물었습니다. 답이 올 때까지 다른 실행은 하지 말고 멈춰 주세요."

    server.run("stdio")


if __name__ == "__main__":
    main()
