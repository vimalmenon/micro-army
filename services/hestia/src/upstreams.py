"""Load and validate Hestia's declarative upstreams.yaml registry.

Invalid configuration raises UpstreamConfigError, aborting startup.
Unresolvable secret references are logged as warnings and do not abort startup.
"""

from __future__ import annotations

import logging
import os
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

logger = logging.getLogger(__name__)

DEFAULT_UPSTREAMS_PATH = str(Path(__file__).resolve().parent.parent / "upstreams.yaml")


class UpstreamConfigError(ValueError):
    """Raised when the registry configuration is invalid."""


class AuthMode(str, Enum):
    none = "none"
    cognito = "cognito"
    bearer = "bearer"
    basic = "basic"
    infisical = "infisical"


class UpstreamRateLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requests_per_minute: int = Field(default=60, gt=0, le=10000)
    burst: int = Field(default=0, ge=0, le=10000)


class UpstreamEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str = Field(min_length=1, max_length=64)
    base_url: str
    auth_mode: AuthMode = Field(
        default=AuthMode.none,
        validation_alias=AliasChoices("auth_mode", "auth"),
    )
    secret_ref: str | None = None
    timeout: float = Field(default=15.0, gt=0)
    cache_ttl: int = Field(default=0, ge=0)
    rate_limit: UpstreamRateLimit | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        stripped = value.strip()
        parsed = urlparse(stripped)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("must be an http(s) URL with a host")
        return stripped

    @field_validator("secret_ref")
    @classmethod
    def _strip_secret_ref(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


def _format_validation_error(entry_label: str, exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "entry"
        parts.append(f"{location}: {error.get('msg', 'invalid value')}")
    return f"upstream '{entry_label}' invalid field(s): " + "; ".join(parts)


def resolve_secret(ref: str) -> dict[str, Any]:
    from infisical_client import get_access_token, list_secrets_at_path

    parts = [p for p in ref.strip("/").split("/") if p]
    if parts and parts[0] == "secrets":
        parts = parts[1:]
    if len(parts) < 2:
        raise ValueError(f"secret_ref '{ref}' must be secrets/<folder>/<key>")
    path = "/" + "/".join(parts[:-1])
    key = parts[-1]
    token = get_access_token()
    if not token:
        raise RuntimeError("no Infisical access token available")
    for secret in list_secrets_at_path(token, path):
        if secret.get("secretKey") == key:
            return {"key": key, "value": secret.get("secretValue", "")}
    raise KeyError(f"secret '{key}' not found at Infisical path {path}")


def _resolve_secret_ref(entry: UpstreamEntry) -> None:
    if entry.secret_ref is not None:
        resolve_secret(entry.secret_ref)


def load_upstreams(path: str | None = None) -> list[UpstreamEntry]:
    """Load validated upstream entries and warn if a secret cannot be resolved."""
    resolved_path = path or os.getenv("UPSTREAMS_PATH", DEFAULT_UPSTREAMS_PATH)
    try:
        with open(resolved_path, "r", encoding="utf-8") as fh:
            data: Any = yaml.safe_load(fh)
    except FileNotFoundError as exc:
        message = f"upstreams registry file not found: {resolved_path}"
        logger.error(message)
        raise UpstreamConfigError(message) from exc
    except yaml.YAMLError as exc:
        message = f"upstreams registry YAML parse error in {resolved_path}: {exc}"
        logger.error(message)
        raise UpstreamConfigError(message) from exc

    raw_entries = data.get("upstreams") if isinstance(data, dict) else None
    if not isinstance(raw_entries, list):
        message = (
            f"upstreams registry {resolved_path}: field 'upstreams' must be a list"
        )
        logger.error(message)
        raise UpstreamConfigError(message)

    entries: list[UpstreamEntry] = []
    seen_names: set[str] = set()
    for index, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            message = (
                f"upstream '#{index}' invalid field(s): entry: "
                "must be a mapping of upstream fields"
            )
            logger.error(message)
            raise UpstreamConfigError(message)

        entry_label = str(raw.get("name") or "").strip() or f"#{index}"
        try:
            entry = UpstreamEntry.model_validate(raw)
        except ValidationError as exc:
            message = _format_validation_error(entry_label, exc)
            logger.error(message)
            raise UpstreamConfigError(message) from exc

        if entry.name in seen_names:
            message = f"duplicate upstream name '{entry.name}' (field 'name')"
            logger.error(message)
            raise UpstreamConfigError(message)
        seen_names.add(entry.name)
        entries.append(entry)

    for entry in entries:
        if entry.secret_ref is None:
            continue
        try:
            _resolve_secret_ref(entry)
        except Exception:
            logger.warning(
                "upstream '%s' secret_ref '%s' could not be resolved; "
                "continuing without it",
                entry.name,
                entry.secret_ref,
            )

    logger.info("loaded %d upstream(s) from %s", len(entries), resolved_path)
    return entries


def load_upstreams_by_name(path: str | None = None) -> dict[str, UpstreamEntry]:
    return {entry.name: entry for entry in load_upstreams(path)}
