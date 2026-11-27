"""Start the server packaged beside this launcher using an interpreter with the MCP SDK."""
import os
import shutil
import sys
from importlib.util import find_spec
from pathlib import Path

def interpreter() -> str:
    configured = os.environ.get("PEEKIT_PYTHON")
    if configured:
        if not Path(configured).is_absolute():
            raise SystemExit("Set PEEKIT_PYTHON to the absolute path of the installed Python interpreter.")
        return configured
    if find_spec("mcp"):
        return sys.executable
    # A pipx/uv tool entry points into its installed environment. Run this plugin's own server.
    entry = shutil.which("peekit-checkit")
    if entry and Path(entry).is_absolute():
        executable = Path(entry).resolve()
        workspace = Path(os.environ.get("PEEKIT_WORKSPACE") or os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd()).resolve()
        python = executable.with_name("python.exe" if os.name == "nt" else "python")
        if not executable.is_relative_to(workspace) and python.is_file():
            return str(python)
    raise SystemExit("Install peekit-checkit in a virtual environment and set PEEKIT_PYTHON to its Python interpreter.")


if __name__ == "__main__":
    python = interpreter()
    os.execv(python, [python, "-I", str(Path(__file__).with_name("server.py"))])
