"""Loader for the declarative upstreams.yaml registry (Agora).

Reads ``upstreams.yaml`` and validates every entry into an ``UpstreamEntry``
Pydantic model instance. Validation is fail-loud: malformed entries, invalid
field values, and duplicate upstream names raise ``UpstreamConfigError`` with a
message naming the offending upstream and field. ``logger.error`` is emitted
before raising on validation failure, and ``logger.info`` records the loaded
upstream count on success.

Secret-reference resolution (``resolve_upstream_secrets``) is a deliberate
fail-loud exception to Agora's fail-soft pattern: an unknown or unreadable
secret reference raises ``UpstreamConfigError`` naming the upstream and
``secret_ref`` field so startup fails instead of running with missing
credentials.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
from collections.abc import Awaitable, Callable
from enum import Enum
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

DEFAULT_UPSTREAMS_PATH = "/app/src/upstreams.yaml"


class UpstreamConfigError(ValueError):
    """Raised when upstreams.yaml is missing, malformed, or has invalid entries."""


class AuthMode(str, Enum):
    """Supported auth modes for an upstream entry."""

    none = "none"
    cognito = "cognito"
    bearer = "bearer"
    basic = "basic"
    infisical = "infisical"


class UpstreamRateLimit(BaseModel):
    """Per-upstream rate-limit configuration."""

    model_config = ConfigDict(extra="forbid")

    requests_per_minute: int = Field(default=60, gt=0, le=10000)
    burst: int = Field(default=0, ge=0, le=10000)


class UpstreamEntry(BaseModel):
    """One validated upstream entry from upstreams.yaml."""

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
        stripped = value.strip()
        return stripped or None


def _format_validation_error(entry_label: str, exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "entry"
        parts.append(f"{location}: {error.get('msg', 'invalid value')}")
    return f"upstream '{entry_label}' invalid field(s): " + "; ".join(parts)


def load_upstreams(path: str | None = None) -> list[UpstreamEntry]:
    """Load upstreams.yaml and return validated UpstreamEntry model instances.

    Raises UpstreamConfigError (after logger.error) on missing/malformed files,
    invalid entries, or duplicate upstream names.
    """
    resolved_path = path or os.getenv("UPSTREAMS_PATH", DEFAULT_UPSTREAMS_PATH)
    try:
        with open(resolved_path, "r", encoding="utf-8") as fh:
            data: Any = yaml.safe_load(fh) or {}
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
        raw_name = ""
        if isinstance(raw, dict):
            raw_name = str(raw.get("name") or "").strip()
        entry_label = raw_name or f"#{index}"

        if not isinstance(raw, dict):
            message = (
                f"upstream '{entry_label}' invalid field(s): entry: "
                "must be a mapping of upstream fields"
            )
            logger.error(message)
            raise UpstreamConfigError(message)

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

    logger.info("loaded %d upstream(s) from %s", len(entries), resolved_path)
    return entries


def load_upstreams_by_name(path: str | None = None) -> dict[str, UpstreamEntry]:
    """Load upstreams.yaml and return validated entries keyed by upstream name."""
    return {entry.name: entry for entry in load_upstreams(path)}


SecretResolver = Callable[[str], Awaitable[Any]]


async def _default_secret_resolver(secret_ref: str) -> Any:
    """Resolve a secret_ref through the shared AWS Secrets Manager helper."""
    from shared.secret_manager import SecretsManager

    return await asyncio.to_thread(SecretsManager.get_secret, secret_ref)


async def resolve_upstream_secrets(
    entries: list[UpstreamEntry],
    *,
    resolver: SecretResolver | None = None,
) -> dict[str, Any]:
    """Resolve every upstream secret_ref via shared/secret_manager.py.

    Deliberate fail-loud exception to the fail-soft pattern: an unknown or
    unreadable secret reference raises UpstreamConfigError (after
    logger.error) naming the offending upstream and the ``secret_ref`` field,
    instead of starting with a missing credential.

    Returns a mapping of upstream name -> resolved secret payload.
    """
    resolve = resolver or _default_secret_resolver
    resolved: dict[str, Any] = {}
    for entry in entries:
        if not entry.secret_ref:
            continue
        try:
            result = resolve(entry.secret_ref)
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:
            message = (
                f"upstream '{entry.name}' invalid field(s): secret_ref: "
                f"unknown secret reference '{entry.secret_ref}' "
                f"({type(exc).__name__})"
            )
            logger.error(message)
            raise UpstreamConfigError(message) from exc
        if result is None:
            message = (
                f"upstream '{entry.name}' invalid field(s): secret_ref: "
                f"unknown secret reference '{entry.secret_ref}'"
            )
            logger.error(message)
            raise UpstreamConfigError(message)
        resolved[entry.name] = result
    logger.info("resolved %d upstream secret reference(s)", len(resolved))
    return resolved
