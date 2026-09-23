"""Runtime configuration, read from environment variables (no secrets involved)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _default_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "mcp-spain-open-data"


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a number, got {raw!r}") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_log_level(name: str, default: LogLevel) -> LogLevel:
    raw = (os.environ.get(name) or default).strip().upper()
    if raw not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError(f"Environment variable {name} must be a log level, got {raw!r}")
    return raw  # type: ignore[return-value]


@dataclass(frozen=True)
class Settings:
    """All tunables in one place. Every field can be overridden with an `MCP_SPAIN_*` env var."""

    ine_base_url: str = "https://servicios.ine.es/wstempus/js/ES"
    datosgob_base_url: str = "https://datos.gob.es/apidata"
    timeout_s: float = 20.0
    max_retries: int = 3
    backoff_base_s: float = 0.5
    cache_enabled: bool = True
    cache_dir: Path = field(default_factory=_default_cache_dir)
    # Catalogue data (operations, tables, series lists) changes rarely; observations change on release days.
    catalog_ttl_s: float = 24 * 3600
    data_ttl_s: float = 6 * 3600
    log_level: LogLevel = "INFO"
    user_agent: str = "mcp-spain-open-data/0.1 (+https://github.com/luislaraa/mcp-spain-open-data)"

    @classmethod
    def from_env(cls) -> Settings:
        defaults = cls()
        cache_dir = os.environ.get("MCP_SPAIN_CACHE_DIR")
        return cls(
            ine_base_url=os.environ.get("MCP_SPAIN_INE_BASE_URL", defaults.ine_base_url).rstrip("/"),
            datosgob_base_url=os.environ.get("MCP_SPAIN_DATOSGOB_BASE_URL", defaults.datosgob_base_url).rstrip("/"),
            timeout_s=_env_float("MCP_SPAIN_TIMEOUT_S", defaults.timeout_s),
            max_retries=int(_env_float("MCP_SPAIN_MAX_RETRIES", defaults.max_retries)),
            backoff_base_s=_env_float("MCP_SPAIN_BACKOFF_BASE_S", defaults.backoff_base_s),
            cache_enabled=_env_bool("MCP_SPAIN_CACHE_ENABLED", defaults.cache_enabled),
            cache_dir=Path(cache_dir) if cache_dir else defaults.cache_dir,
            catalog_ttl_s=_env_float("MCP_SPAIN_CATALOG_TTL_S", defaults.catalog_ttl_s),
            data_ttl_s=_env_float("MCP_SPAIN_DATA_TTL_S", defaults.data_ttl_s),
            log_level=_env_log_level("MCP_SPAIN_LOG_LEVEL", defaults.log_level),
        )
