"""Runtime source registry: built-in external providers plus per-host request headers.

Headers come from the user's sources.json in the PeekIt state folder, never from the workspace,
so a checked-out project cannot direct the user's tokens to another host. Values may reference
environment variables as ${NAME}. The file is read on each request, so a broken or missing setting
only affects the external source that needs it. GitHub sources use the gh CLI's own login.

    {"headers": {"api.example.com": {"Authorization": "Bearer ${EXAMPLE_TOKEN}"}}}
"""
import json
import os
import re
from collections.abc import Callable
from pathlib import Path

from ..core import default_registry
from ..core.http_source import HttpSource
from ..core.sources import SourceRegistry
from .state import user_state_home
from ..core.webdav_source import WebDavCalendarSource

VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def sources_config_path() -> Path:
    return user_state_home() / "sources.json"


def host_headers(path: Path) -> Callable[[str], dict[str, str]]:
    """Return a lookup from a host name to the headers configured for it."""
    def expand(match):
        name = match.group(1)
        if name not in os.environ:
            raise ValueError(f"소스 설정에 쓴 환경변수가 없습니다: {name}")
        return os.environ[name]

    def lookup(host: str) -> dict[str, str]:
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise ValueError(f"소스 설정 파일을 읽을 수 없습니다: {path}") from exc
        table = config.get("headers", {}) if isinstance(config, dict) else None
        headers = table.get(host, {}) if isinstance(table, dict) else None
        if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
            raise ValueError(f"소스 설정의 headers 형식을 확인해 주세요: {path}")
        return {name: VARIABLE.sub(expand, value) for name, value in headers.items()}

    return lookup


def configured_registry(root: str | Path) -> SourceRegistry:
    lookup = host_headers(sources_config_path())
    return default_registry(root, http=HttpSource(host_headers=lookup),
                            webdav=WebDavCalendarSource(host_headers=lookup))
