"""Agora request/response models.

Health payloads reuse the canonical ``shared.health.HealthResponse`` contract
(imported from ``shared.health``, never redefined) so aggregators keyed off
``service``/``status`` keep working. Agora-specific models describe gateway
error bodies and the configured upstream registry summary.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from shared.health import HealthResponse, build_health

AGORA_SERVICE_NAME = "agora"


def agora_health_payload() -> HealthResponse:
    """Return Agora's canonical health payload (service='agora', status='ok')."""
    return build_health(AGORA_SERVICE_NAME)


class ErrorResponse(BaseModel):
    """Standard error body returned by the Agora gateway."""

    model_config = ConfigDict(extra="forbid")

    detail: str


class UpstreamSummary(BaseModel):
    """Public summary of one configured upstream (never includes credentials)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    base_url: str
    auth_mode: str = "none"
    timeout: float = Field(default=15.0, gt=0)


class UpstreamListResponse(BaseModel):
    """Payload listing the configured upstreams."""

    model_config = ConfigDict(extra="forbid")

    upstreams: list[UpstreamSummary] = []
