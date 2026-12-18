"""Declarative upstream registry schema for Agora."""

from enum import Enum
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AuthMode(str, Enum):
    none = "none"
    cognito = "cognito"
    bearer = "bearer"
    basic = "basic"
    infisical = "infisical"


class RateLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requests_per_minute: int = Field(ge=1)
    burst: int = Field(default=0, ge=0)


class Upstream(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    base_url: str
    auth_mode: AuthMode = AuthMode.none
    secret_ref: str | None = None
    timeout: float = Field(default=15.0, gt=0)
    cache_ttl: int = Field(default=0, ge=0)
    rate_limit: RateLimit | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("base_url scheme must be http or https")
        if not parsed.netloc:
            raise ValueError("base_url must include a host")
        return value


class UpstreamConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    upstreams: list[Upstream]


def build_upstream_config(raw: dict) -> UpstreamConfig:
    """Validate a raw upstream registry mapping."""
    return UpstreamConfig.model_validate(raw)
