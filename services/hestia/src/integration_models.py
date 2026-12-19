"""API models for admin integration settings."""

from typing import Any

from pydantic import BaseModel, Field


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
    items: list[IntegrationResponse] = Field(default_factory=list)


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
