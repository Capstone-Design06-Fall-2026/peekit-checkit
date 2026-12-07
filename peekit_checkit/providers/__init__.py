"""Providers behind PeekIt's internal model. The core sees only `structured(system, prompt, schema)`.

The person chooses the provider; nothing here picks one by what is installed or which key exists, and
there is no default. Until a choice is saved, every internal model call fails and plans are blocked.
"""
from __future__ import annotations

import os
import time

from ..core.llm import LLMError
from . import config
from .api import AnthropicLLM, OpenAICompatibleLLM
from .cli import INNER, AgyCliLLM, ClaudeCliLLM, CodexCliLLM, CliLLM
from .session import SessionLLM

LABELS = {"claude-session": "Claude Code 세션 모델", "anthropic": "Anthropic API", "openai": "OpenAI 호환 API",
          "claude-cli": "Claude CLI", "codex-cli": "Codex CLI", "agy-cli": "Antigravity CLI"}
KINDS = {"claude-session": "session", "anthropic": "api", "openai": "api",
         "claude-cli": "cli", "codex-cli": "cli", "agy-cli": "cli"}
CLIS: dict[str, type[CliLLM]] = {"claude-cli": ClaudeCliLLM, "codex-cli": CodexCliLLM, "agy-cli": AgyCliLLM}
NOTES = {"claude-session": "이 Claude Code 세션이 쓰는 계정으로 답합니다. 키가 필요 없습니다.",
         "codex-cli": "Codex CLI는 자체 지시문 때문에 호출마다 2만 토큰쯤 씁니다.",
         "agy-cli": "Antigravity CLI는 자체 지시문 때문에 호출마다 1만 토큰쯤 쓰고, 대화 기록을 남깁니다."}
NOT_CHOSEN = "내부 모델을 아직 고르지 않음. 피킷 패널의 모델 설정에서 골라 주세요."
TEST_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
               "additionalProperties": False}


def build(settings: config.Settings, provider: str | None = None):
    """The model object for provider (default: the chosen one) under settings."""
    p = provider or settings.provider
    if not p:
        raise LLMError(NOT_CHOSEN)
    model = settings.model(p)
    if p == "claude-session":
        return SessionLLM(model or "haiku")
    if p in CLIS:
        return CLIS[p](model)
    key, _ = config.find_key(p)
    if not key:
        raise LLMError(f"{LABELS[p]} 키가 없음. 사용자 상태 폴더의 .env({config.keys_file()})에 "
                       f"{config.API_KEYS[p]}=... 로 넣어 주세요.")
    if p == "openai" and not model:
        raise LLMError("OpenAI 호환 API의 모델을 아직 고르지 않음. 피킷 패널의 모델 설정에서 골라 주세요.")
    cls = AnthropicLLM if p == "anthropic" else OpenAICompatibleLLM
    return cls(model, api_key=key, base_url=settings.base_url(p) or None)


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
        row = {"id": p, "label": LABELS[p], "kind": KINDS[p], "model": settings.model(p)}
        if p in CLIS:
            row["installed"] = CLIS[p]().installed()
        elif KINDS[p] == "api":
            row["base_url"] = settings.base_url(p)
            try:
                _, source = config.find_key(p)
            except config.SettingsError as exc:
                source, error = "", str(exc)
            row["key"] = source or None
        if p in NOTES:
            row["note"] = NOTES[p]
        rows.append(row)
    return {"provider": settings.provider, "origin": settings.origin, "providers": rows,
            "keys_file": str(config.keys_file()), "error": error}


def models(provider: str) -> list[str]:
    """The provider's model list. Raises LLMError when it cannot be fetched (the panel then offers typing)."""
    if provider not in config.PROVIDERS:
        raise LLMError(f"알 수 없는 제공자입니다: {provider}")
    if provider == "claude-session":
        return SessionLLM().models()
    if provider in CLIS:
        return CLIS[provider]().models()
    try:
        settings = config.load()
    except config.SettingsError:
        settings = config.Settings()
    key, _ = config.find_key(provider)
    if not key:
        raise LLMError(f"{LABELS[provider]} 키가 없어 모델 목록을 가져올 수 없음")
    cls = AnthropicLLM if provider == "anthropic" else OpenAICompatibleLLM
    return cls(settings.model(provider), api_key=key, base_url=settings.base_url(provider) or None).models()


def test() -> dict:
    """Send a tiny request with the current settings: {ok, ms, model} or {ok: False, ms, error}."""
    started = time.time()
    try:
        answer, usage = ConfiguredLLM().structured("Answer with the JSON object requested.",
                                                   'Return {"ok": true}.', TEST_SCHEMA)
    except LLMError as exc:
        return {"ok": False, "ms": round((time.time() - started) * 1000), "error": str(exc)}
    return {"ok": answer.get("ok") is True, "ms": usage.get("ms", 0), "model": usage.get("model", "")}


__all__ = ["AnthropicLLM", "ConfiguredLLM", "OpenAICompatibleLLM", "SessionLLM", "build", "describe", "models",
           "test"]
