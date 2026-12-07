"""Which provider and model PeekIt's internal model uses, and where API keys come from.

Both files live in the per-user state folder, never in a workspace:
  llm.json   the chosen provider and, per provider, the last model and base URL
  .env       API keys the person keeps there, one KEY=value per line (ANTHROPIC_API_KEY, OPENAI_API_KEY)

There is no default provider: until the person chooses one, the internal model is not called and plans
are blocked (fail-safe).

Order of precedence:
  provider/model/URL  llm.json, then PEEKIT_LLM_PROVIDER / PEEKIT_LLM_MODEL / PEEKIT_LLM_BASE_URL
  API key             .env in the user state folder, then the environment variable of the same name
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..runtime.state import user_state_home

PROVIDERS = ("claude-session", "anthropic", "openai", "claude-cli", "codex-cli", "agy-cli")
DEFAULT_MODELS = {"claude-session": "haiku", "anthropic": "claude-haiku-5-5", "claude-cli": "haiku"}
API_KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
KEY_SOURCES = ("file", "env")


class SettingsError(ValueError):
    """llm.json or .env exists but cannot be used."""


@dataclass
class Settings:
    # None until the person chooses.
    provider: str | None = None
    # Per provider: {"model": ..., "base_url": ...}. Values not set fall back to the provider's default.
    providers: dict[str, dict[str, str]] = field(default_factory=dict)
    # Where provider came from: "file", "env" or "none".
    origin: str = "none"

    def model(self, provider: str | None = None) -> str:
        p = provider or self.provider or ""
        return self.providers.get(p, {}).get("model") or DEFAULT_MODELS.get(p, "")

    def base_url(self, provider: str | None = None) -> str:
        return self.providers.get(provider or self.provider or "", {}).get("base_url", "")


def settings_file() -> Path:
    return user_state_home() / "llm.json"


def keys_file() -> Path:
    return user_state_home() / ".env"


def _regular(path: Path) -> bool:
    """True for a plain file. A link or a folder in its place, or a linked state folder, is refused.
    Missing is False."""
    if path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise SettingsError(f"{path.name}은 일반 파일이어야 합니다.")
    return path.is_file()


def write_private(path: Path, text: str):
    """Replace path with text, readable by the owner only. The old file stays until the new one is complete."""
    folder = path.parent
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    _regular(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=folder)
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load() -> Settings:
    """Read the current settings. Called before every internal model call, so a change needs no restart."""
    path = settings_file()
    if _regular(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SettingsError(f"모델 설정(llm.json)을 읽을 수 없습니다: {exc}") from exc
        if not isinstance(data, dict) or data.get("provider") not in PROVIDERS:
            raise SettingsError("모델 설정(llm.json)의 provider가 올바르지 않습니다.")
        raw = data.get("providers") if isinstance(data.get("providers"), dict) else {}
        providers = {p: {k: v for k, v in raw[p].items() if k in ("model", "base_url") and isinstance(v, str)}
                     for p in PROVIDERS if isinstance(raw.get(p), dict)}
        return Settings(data["provider"], providers, "file")
    provider = os.environ.get("PEEKIT_LLM_PROVIDER", "").strip()
    if not provider:
        return Settings()
    if provider not in PROVIDERS:
        raise SettingsError(f"PEEKIT_LLM_PROVIDER는 {', '.join(PROVIDERS)} 가운데 하나여야 합니다.")
    entry = {k: os.environ.get(name, "").strip() for k, name in
             (("model", "PEEKIT_LLM_MODEL"), ("base_url", "PEEKIT_LLM_BASE_URL"))}
    return Settings(provider, {provider: {k: v for k, v in entry.items() if v}}, "env")


def save(provider: str, *, model: str | None = None, base_url: str | None = None) -> Settings:
    """Choose provider and remember its model and URL. None leaves a remembered value as it was."""
    if provider not in PROVIDERS:
        raise SettingsError(f"알 수 없는 제공자입니다: {provider}")
    try:
        current = load()
    except SettingsError:
        current = Settings()
    providers = {p: dict(v) for p, v in current.providers.items()} if current.origin == "file" else {}
    entry = providers.setdefault(provider, {})
    for k, v in (("model", model), ("base_url", base_url)):
        if v is not None:
            if v.strip():
                entry[k] = v.strip()
            else:
                entry.pop(k, None)
    write_private(settings_file(), json.dumps({"provider": provider, "providers": providers},
                                              ensure_ascii=False, indent=2) + "\n")
    return load()


def _read_keys() -> dict[str, str]:
    path = keys_file()
    if not _regular(path):
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):]
        name, sep, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        if sep and name.strip() in API_KEYS.values() and value:
            out[name.strip()] = value
    return out


def find_key(protocol: str) -> tuple[str, str]:
    """(key, source) for an API protocol, source one of KEY_SOURCES. ("", "") when there is none."""
    name = API_KEYS[protocol]
    found = (("file", _read_keys().get(name, "")), ("env", os.environ.get(name, "").strip()))
    return next(((k, s) for s, k in found if k), ("", ""))
