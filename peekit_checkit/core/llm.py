"""The small model PeekIt itself calls. The Anthropic SDK is imported only when a call is made, so the
engine keeps running under a bare interpreter. The key comes from ANTHROPIC_API_KEY."""
from __future__ import annotations

import json
import time

MODEL = "claude-haiku-5-5"
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


class LLMError(RuntimeError):
    """The call did not produce a usable answer. `usage` keeps what the failed call still cost."""

    def __init__(self, message: str, usage: dict | None = None):
        super().__init__(message)
        self.usage = usage


def usage_of(response, model: str, started: float) -> dict:
    u = getattr(response, "usage", None)
    out = {k: int(getattr(u, k, 0) or 0) for k in USAGE_KEYS}
    out.update(model=getattr(response, "model", model), ms=round((time.time() - started) * 1000))
    return out


class AnthropicLLM:
    """Claude through the official SDK, with the answer constrained to a JSON schema (structured outputs)."""

    def __init__(self, model: str = MODEL, *, client=None, max_tokens: int = 16000):
        self.model = model
        self.max_tokens = max_tokens
        self._client = client

    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(max_retries=4)
        return self._client

    def structured(self, system: str, prompt: str, schema: dict) -> tuple[dict, dict]:
        """Return (decoded JSON, usage). Raises LLMError on API errors, refusals and truncated answers."""
        try:
            import anthropic
        except ImportError as exc:
            raise LLMError("anthropic 패키지가 설치되지 않음") from exc
        started = time.time()
        try:
            response = self.client().messages.create(
                model=self.model, max_tokens=self.max_tokens, system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"format": {"type": "json_schema", "schema": schema}})
        except (anthropic.AnthropicError, TypeError) as exc:  # Missing credentials raise TypeError.
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        usage = usage_of(response, self.model, started)
        if response.stop_reason == "refusal":
            raise LLMError("모델이 답을 거절함 (refusal)", usage)
        if response.stop_reason == "max_tokens":
            raise LLMError(f"답이 max_tokens({self.max_tokens})에서 잘림", usage)
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise LLMError("답에 텍스트 블록이 없음", usage)
        try:
            return json.loads(text), usage
        except ValueError as exc:
            raise LLMError(f"답을 JSON으로 읽을 수 없음: {exc}", usage) from exc
