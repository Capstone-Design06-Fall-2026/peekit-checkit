"""The Claude Code session's own model, called by the PeekIt plugin on this process's behalf.

No key and no extra login: whatever the session uses (subscription, API key, a company proxy) answers.
It works only inside a Claude Code session with the PeekIt plugin, which takes the request through the
local channel (runtime.channel) and runs it with `$.model.complete`."""
from __future__ import annotations

import json
import time

from ..core.llm import USAGE_KEYS, LLMError

TIMEOUT = 300
_channel = None


def attach(channel):
    """The server hands over its local channel when it starts."""
    global _channel
    _channel = channel


class SessionLLM:
    def __init__(self, model: str = "haiku", *, timeout: float = TIMEOUT, max_tokens: int = 16000):
        self.model = model
        self.timeout = timeout
        self.max_tokens = max_tokens

    def structured(self, system: str, prompt: str, schema: dict) -> tuple[dict, dict]:
        from ..runtime.channel import ChannelError
        if _channel is None:
            raise LLMError("Claude Code 세션 모델은 피킷 플러그인이 켜진 Claude Code 세션에서만 쓸 수 있음")
        started = time.time()
        request = {"model": self.model or "haiku", "system": system, "prompt": prompt, "schema": schema,
                   "maxTokens": self.max_tokens}
        try:
            result = _channel.ask(request, self.timeout)
        except ChannelError as exc:
            raise LLMError(str(exc)) from exc
        u = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        usage = {k: int(u.get(k) or 0) for k in USAGE_KEYS}
        usage.update(model=str(result.get("model") or self.model), ms=round((time.time() - started) * 1000))
        if not result.get("isAnswered"):
            why = " ".join(str(result[k]) for k in ("reason", "status", "error") if result.get(k))
            raise LLMError(f"Claude Code 세션 모델이 답하지 않음: {why or '이유 없음'}", usage)
        try:
            answer = json.loads(str(result.get("text") or ""))
        except ValueError as exc:
            raise LLMError(f"세션 모델의 답을 JSON으로 읽을 수 없음: {exc}", usage) from exc
        if not isinstance(answer, dict):
            raise LLMError("세션 모델의 답이 객체가 아님", usage)
        return answer, usage

    def models(self) -> list[str]:
        # Aliases Claude Code resolves to the latest model of each tier.
        return ["haiku", "sonnet", "opus", "fable"]
