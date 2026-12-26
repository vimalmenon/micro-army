"""API schemas for the QA feature scanner (COM-53)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class QaAnalyzeRequest(BaseModel):
    profile: str | None = None
    feature: str | None = None


class QaFeatureScanResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    generated_at: str = ""
    profile: str = ""
    feature_count: int = 0
    features: list[dict[str, Any]] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)
    scope: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    degraded: bool = False


class QaFeatureDocListResponse(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    count: int = 0
