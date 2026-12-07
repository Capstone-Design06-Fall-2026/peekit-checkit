"""What the core needs from the small model PeekIt itself calls. The core never knows which provider
answers: implementations live in peekit_checkit.providers, and tests pass a fake."""
from __future__ import annotations

from typing import Protocol

USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


class LLMError(RuntimeError):
    """The call did not produce a usable answer. `usage` keeps what the failed call still cost."""

    def __init__(self, message: str, usage: dict | None = None):
        super().__init__(message)
        self.usage = usage


class StructuredLLM(Protocol):
    def structured(self, system: str, prompt: str, schema: dict) -> tuple[dict, dict]:
        """Return (an object matching the JSON schema, usage). usage has USAGE_KEYS, `model` and `ms`.
        Raise LLMError when no usable answer comes back."""
        ...
