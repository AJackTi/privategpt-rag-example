"""Configuration loading and validation for privategpt-rag-example."""

from __future__ import annotations

import ipaddress
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import dotenv_values

DEFAULT_BASE_URL = "http://127.0.0.1:8080"


class ConfigError(ValueError):
    """Raised when PrivateGPT client configuration is invalid."""


def is_loopback_url(url: str) -> bool:
    """True when the URL host is `localhost` or a loopback IP address."""
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_base_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    # Never echo the raw value: a malformed URL may contain a password.
    try:
        parsed = urlparse(cleaned)
        parsed.port  # raises ValueError when the port is not a valid number
    except ValueError:
        raise ConfigError("Invalid PGPT_BASE_URL: malformed host or port.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ConfigError(
            "Invalid PGPT_BASE_URL. Must be an http:// or https:// URL with host and no embedded credentials."
        )
    return cleaned


@dataclass(frozen=True)
class Settings:
    """Validated runtime settings for PrivateGPT v1.0.1 REST/SSE client."""

    base_url: str = DEFAULT_BASE_URL
    auth_header: str | None = field(default=None, repr=False)
    default_collection: str = "clinical_vault"
    vault_dir: Path = Path("data/vault")
    timeout_seconds: float = 60.0
    max_upload_bytes: int = 10 * 1024 * 1024
    model: str = "qwen2.5:3b"
    offline_mode: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _validate_base_url(self.base_url))
        if self.offline_mode and not is_loopback_url(self.base_url):
            raise ConfigError(
                "PGPT_BASE_URL must be a loopback address while PGPT_OFFLINE_MODE=true. "
                "Set PGPT_OFFLINE_MODE=false to allow a remote PrivateGPT server."
            )
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ConfigError(
                f"Invalid PGPT_TIMEOUT_SECONDS={self.timeout_seconds!r}. Must be finite and > 0."
            )
        if self.max_upload_bytes <= 0:
            raise ConfigError(
                f"Invalid PGPT_MAX_UPLOAD_MB / max_upload_bytes={self.max_upload_bytes}. Must be > 0."
            )


def _get_env(env_map: dict[str, str], name: str, default: str = "") -> str:
    return env_map.get(name, default).strip()


def _parse_float(env_map: dict[str, str], name: str, default: float) -> float:
    raw = _get_env(env_map, name)
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError as exc:
        raise ConfigError(f"Invalid float for {name}={raw!r}.") from exc
    if not math.isfinite(val) or val <= 0:
        raise ConfigError(f"Invalid {name}={raw!r}. Must be a finite number > 0.")
    return val


def _parse_bool(env_map: dict[str, str], name: str, default: bool) -> bool:
    raw = _get_env(env_map, name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"Invalid {name}={raw!r}. Must be true or false.")


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from optional `.env` and process env without mutating `os.environ`."""
    if env_file is not None:
        target_env = env_file
    else:
        env_override = os.getenv("RAG_ENV_FILE", "").strip()
        target_env = Path(env_override) if env_override else Path(".env")

    merged: dict[str, str] = {}
    if target_env.is_file():
        for k, v in dotenv_values(target_env).items():
            if v is not None:
                merged[k] = v
    merged.update(os.environ)

    max_upload_mb = _parse_float(merged, "PGPT_MAX_UPLOAD_MB", 10.0)
    return Settings(
        base_url=_get_env(merged, "PGPT_BASE_URL", DEFAULT_BASE_URL) or DEFAULT_BASE_URL,
        auth_header=_get_env(merged, "PGPT_AUTH_HEADER") or None,
        default_collection=_get_env(merged, "PGPT_DEFAULT_COLLECTION", "clinical_vault") or "clinical_vault",
        vault_dir=Path(_get_env(merged, "PGPT_VAULT_DIR") or "data/vault"),
        timeout_seconds=_parse_float(merged, "PGPT_TIMEOUT_SECONDS", 60.0),
        max_upload_bytes=int(max_upload_mb * 1024 * 1024),
        model=_get_env(merged, "PGPT_MODEL", "qwen2.5:3b") or "qwen2.5:3b",
        offline_mode=_parse_bool(merged, "PGPT_OFFLINE_MODE", True),
    )
