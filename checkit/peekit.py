"""Public benchmark entry point for the shared Peek/Check rules."""
try:
    from peekit.core.rules import *  # noqa: F403 (legacy public API)
except ModuleNotFoundError as exc:
    if exc.name != "peekit":
        raise
    from ui.core.rules import *  # noqa: F403
