"""Start the plugin's MCP server the way Claude Code does: the command in the manifest at the repository root."""
import json
import os
import subprocess
from pathlib import Path

from mcp import StdioServerParameters

ROOT = Path(__file__).resolve().parents[1]


def manifest() -> dict:
    return json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))


def hooks() -> dict:
    return json.loads((ROOT / "hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]


def server_params(cwd: Path, env: dict) -> StdioServerParameters:
    """The server gets only env and what uv needs. uv keeps its cache even when env moves the home folder."""
    (server,) = manifest()["mcpServers"].values()
    cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
    base = {"PATH": os.environ["PATH"], "UV_CACHE_DIR": cache,
            **{k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ}}
    return StdioServerParameters(command=server["command"], cwd=cwd, env={**base, **env},
                                 args=[a.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)) for a in server["args"]])
