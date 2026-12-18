"""Models for stored integration and webhook configuration records."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator


def _now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


class IntegrationConfig(BaseModel):
    id: str
    app: str = "integrations"
    name: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""
    actor: str = ""
    updated_by: str = ""

    @field_validator("created_at", "updated_at")
    @classmethod
    def validate_iso_timestamps(cls, value: str) -> str:
        if not value:
            return value
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            raise ValueError("must be an ISO 8601 timestamp") from exc
        return value


def build_integration_config(
    id: str,
    name: str,
    *,
    app: str = "integrations",
    enabled: bool = True,
    config: dict[str, Any] | None = None,
    actor: str = "",
    created_at: str = "",
    updated_at: str = "",
    updated_by: str = "",
) -> IntegrationConfig:
    """Build an integration config record, stamping any missing timestamps."""
    return IntegrationConfig(
        id=id,
        app=app,
        name=name,
        enabled=enabled,
        config={} if config is None else config,
        created_at=created_at or _now(),
        updated_at=updated_at or _now(),
        actor=actor,
        updated_by=updated_by,
    )


class IntegrationConfigListResponse(BaseModel):
    items: list[IntegrationConfig] = Field(default_factory=list)
