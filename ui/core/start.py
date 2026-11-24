"""Start the server packaged beside this launcher using an interpreter with the MCP SDK."""
import os
import shutil
import sys
from importlib.util import find_spec
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    server = str(root / "core/server.py")
    python = os.environ.get("PEEKIT_PYTHON")
    if python or find_spec("mcp"):
        python = python or sys.executable
        os.execv(python, [python, "-I", server])
    # A wheel installed via pipx or uv tool has its own SDK-enabled interpreter on PATH.
    entry = shutil.which("peekit-server")
    if entry:
        os.execv(entry, [entry])
    if uv := shutil.which("uv"):
        os.execv(uv, [uv, "run", "--no-project", "--with", "mcp==2.2.0", "python", "-I", server])
    raise SystemExit("Install peekit-checkit in the active Python environment, or set PEEKIT_PYTHON.")
