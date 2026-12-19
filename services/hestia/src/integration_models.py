"""API models for admin integration settings."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class IntegrationResponse(BaseModel):
    id: str
    name: str = ""
    type: str = ""
    description: str = ""
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    created_at: str | None = None
    updated_at: str | None = None
    updated_by: str | None = None


class IntegrationListResponse(BaseModel):
    items: list["IntegrationResponse | IntegrationItem"] = Field(default_factory=list)


class IntegrationUpdateRequest(BaseModel):
    enabled: bool


class IntegrationTestResponse(BaseModel):
    integration_id: str
    success: bool
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    tested_at: str


class IntegrationEnableRequest(BaseModel):
    enabled: bool = True


class IntegrationDisableRequest(BaseModel):
    enabled: bool = False


class IntegrationEnableResponse(IntegrationResponse):
    pass


class IntegrationDisableResponse(IntegrationResponse):
    pass


def _validate_iso_timestamp(value: str) -> str:
    if not value:
        return value
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise ValueError("must be an ISO 8601 timestamp") from exc
    return value


class IntegrationItem(BaseModel):
    id: str
    name: str = ""
    enabled: bool = True
    created_at: str = ""
    updated_at: str = ""

    @field_validator("created_at", "updated_at")
    @classmethod
    def _iso_timestamp(cls, value: str) -> str:
        return _validate_iso_timestamp(value)


class IntegrationStateUpdate(BaseModel):
    id: str
    enabled: bool
    updated_at: str = ""

    @field_validator("updated_at")
    @classmethod
    def _iso_timestamp(cls, value: str) -> str:
        return _validate_iso_timestamp(value)


IntegrationStateUpdateResponse = IntegrationStateUpdate
