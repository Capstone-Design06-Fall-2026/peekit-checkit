"""Providers behind PeekIt's internal model. The core sees only `structured(system, prompt, schema)`.

The person chooses the provider; nothing here picks one by what is installed or which key exists. With no
choice saved, the internal model is Anthropic's claude-haiku-5-5 with the key from the environment, as before.
"""
from __future__ import annotations

import os
import time

from ..core.llm import LLMError
from . import config
from .api import AnthropicLLM, OpenAICompatibleLLM
from .cli import INNER, AgyCliLLM, ClaudeCliLLM, CodexCliLLM, CliLLM

LABELS = {"anthropic": "Anthropic API", "openai": "OpenAI 호환 API", "claude-cli": "Claude CLI",
          "codex-cli": "Codex CLI", "agy-cli": "Antigravity CLI"}
CLIS: dict[str, type[CliLLM]] = {"claude-cli": ClaudeCliLLM, "codex-cli": CodexCliLLM, "agy-cli": AgyCliLLM}
NOTES = {"codex-cli": "Codex CLI는 자체 지시문 때문에 호출마다 2만 토큰쯤 씁니다.",
         "agy-cli": "Antigravity CLI는 자체 지시문 때문에 호출마다 1만 토큰쯤 쓰고, 대화 기록을 남깁니다."}
TEST_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
               "additionalProperties": False}


def build(settings: config.Settings, provider: str | None = None):
    """The model object for provider (default: the chosen one) under settings."""
    p = provider or settings.provider
    model = settings.model(p)
    if p in CLIS:
        return CLIS[p](model)
    key, _ = config.find_key(p)
    if p == "openai" and not key:
        raise LLMError("OpenAI 호환 API 키가 없음. 피킷 패널의 모델 설정에서 키를 넣어 주세요.")
    cls = AnthropicLLM if p == "anthropic" else OpenAICompatibleLLM
    return cls(model, api_key=key or None, base_url=settings.base_url(p) or None)


class ConfiguredLLM:
    """The internal model as the person configured it, read again on every call (no restart needed).
    Any problem with the settings becomes an LLMError, which the core turns into BLOCK."""

    def current(self, provider: str | None = None):
        if os.environ.get(INNER):
            raise LLMError("피킷 내부 모델이 부른 CLI 안에서는 내부 모델을 다시 부르지 않음")
        try:
            return build(config.load(), provider)
        except config.SettingsError as exc:
            raise LLMError(str(exc)) from exc

    def structured(self, system: str, prompt: str, schema: dict) -> tuple[dict, dict]:
        return self.current().structured(system, prompt, schema)


def describe() -> dict:
    """What the panel shows: the choice, and for each provider its model, URL, key source or install state.
    Never a key's value."""
    error = None
    try:
        settings = config.load()
    except config.SettingsError as exc:
        settings, error = config.Settings(), str(exc)
    rows = []
    for p in config.PROVIDERS:
        row = {"id": p, "label": LABELS[p], "kind": "cli" if p in CLIS else "api", "model": settings.model(p)}
        if p in CLIS:
            row["installed"] = CLIS[p]().installed()
        else:
            row["base_url"] = settings.base_url(p)
            try:
                _, source = config.find_key(p)
            except config.SettingsError as exc:
                source, error = "", str(exc)
            row["key"] = source or None
        if p in NOTES:
            row["note"] = NOTES[p]
        rows.append(row)
    return {"provider": settings.provider, "origin": settings.origin, "providers": rows, "error": error}


def models(provider: str) -> list[str]:
    """The provider's model list. Raises LLMError when it cannot be fetched (the panel then offers typing)."""
    if provider not in config.PROVIDERS:
        raise LLMError(f"알 수 없는 제공자입니다: {provider}")
    try:
        settings = config.load()
    except config.SettingsError:
        settings = config.Settings()
    if provider == "anthropic" and not config.find_key("anthropic")[0]:
        raise LLMError("Anthropic API 키가 없어 모델 목록을 가져올 수 없음")
    return build(settings, provider).models()


def test() -> dict:
    """Send a tiny request with the current settings: {ok, ms, model} or {ok: False, ms, error}."""
    started = time.time()
    try:
        answer, usage = ConfiguredLLM().structured("Answer with the JSON object requested.",
                                                   'Return {"ok": true}.', TEST_SCHEMA)
    except LLMError as exc:
        return {"ok": False, "ms": round((time.time() - started) * 1000), "error": str(exc)}
    return {"ok": answer.get("ok") is True, "ms": usage.get("ms", 0), "model": usage.get("model", "")}


__all__ = ["AnthropicLLM", "ConfiguredLLM", "OpenAICompatibleLLM", "build", "describe", "models", "test"]
