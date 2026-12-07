"""HTTP API providers: Anthropic and any OpenAI-compatible endpoint (OpenAI, OpenRouter, a company proxy).

Each SDK is imported only when a call is made, so the engine keeps running without it. Both constrain the
answer to the JSON schema (structured outputs); there is no fallback for endpoints without it."""
from __future__ import annotations

import json
import time

from ..core.llm import USAGE_KEYS, LLMError


def _usage(model: str, started: float, **counts) -> dict:
    out = {k: int(counts.get(k) or 0) for k in USAGE_KEYS}
    out.update(model=model, ms=round((time.time() - started) * 1000))
    return out


def _decode(text: str | None, usage: dict) -> dict:
    if text is None:
        raise LLMError("답에 텍스트가 없음", usage)
    try:
        return json.loads(text)
    except ValueError as exc:
        raise LLMError(f"답을 JSON으로 읽을 수 없음: {exc}", usage) from exc


class AnthropicLLM:
    """Claude through the official SDK. With no key or URL given, the SDK's own environment variables apply."""

    def __init__(self, model: str = "claude-haiku-5-5", *, api_key: str | None = None, base_url: str | None = None,
                 client=None, max_tokens: int = 16000):
        self.model = model
        self.max_tokens = max_tokens
        self.api_key = api_key or None
        self.base_url = base_url or None
        self._client = client

    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(api_key=self.api_key, base_url=self.base_url, max_retries=4)
        return self._client

    def structured(self, system: str, prompt: str, schema: dict) -> tuple[dict, dict]:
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
        u = getattr(response, "usage", None)
        usage = _usage(getattr(response, "model", self.model), started,
                       **{k: getattr(u, k, 0) for k in USAGE_KEYS})
        if response.stop_reason == "refusal":
            raise LLMError("모델이 답을 거절함 (refusal)", usage)
        if response.stop_reason == "max_tokens":
            raise LLMError(f"답이 max_tokens({self.max_tokens})에서 잘림", usage)
        return _decode(next((b.text for b in response.content if b.type == "text"), None), usage), usage

    def models(self) -> list[str]:
        try:
            return [m.id for m in self.client().models.list(limit=100)]
        except Exception as exc:  # Listing is a convenience: any failure becomes a message.
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc


class OpenAICompatibleLLM:
    """Chat Completions with response_format json_schema (strict), against any compatible base URL."""

    def __init__(self, model: str, *, api_key: str | None = None, base_url: str | None = None, client=None,
                 max_tokens: int = 16000):
        self.model = model
        self.max_tokens = max_tokens
        self.api_key = api_key or None
        self.base_url = base_url or None
        self._client = client

    def client(self):
        if self._client is None:
            import openai
            self._client = openai.OpenAI(api_key=self.api_key, base_url=self.base_url, max_retries=4)
        return self._client

    def structured(self, system: str, prompt: str, schema: dict) -> tuple[dict, dict]:
        try:
            import openai
        except ImportError as exc:
            raise LLMError("openai 패키지가 설치되지 않음") from exc
        if not self.model:
            raise LLMError("OpenAI 호환 API의 모델을 정하지 않음")
        started = time.time()
        try:
            response = self.client().chat.completions.create(
                model=self.model, max_completion_tokens=self.max_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                response_format={"type": "json_schema",
                                 "json_schema": {"name": "answer", "schema": schema, "strict": True}})
        except openai.OpenAIError as exc:
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        u = getattr(response, "usage", None)
        cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0
        usage = _usage(getattr(response, "model", None) or self.model, started,
                       input_tokens=(getattr(u, "prompt_tokens", 0) or 0) - cached,
                       output_tokens=getattr(u, "completion_tokens", 0), cache_read_input_tokens=cached)
        if not getattr(response, "choices", None):
            raise LLMError("답이 비어 있음", usage)
        choice = response.choices[0]
        if getattr(choice.message, "refusal", None):
            raise LLMError(f"모델이 답을 거절함: {choice.message.refusal}", usage)
        if choice.finish_reason == "length":
            raise LLMError(f"답이 max_tokens({self.max_tokens})에서 잘림", usage)
        return _decode(choice.message.content, usage), usage

    def models(self) -> list[str]:
        try:
            return sorted(m.id for m in self.client().models.list())
        except Exception as exc:  # Listing is a convenience: any failure becomes a message.
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
