"""Declarative rate-limit configuration for Agora."""

from pydantic import BaseModel, ConfigDict


class TokenRateLimit(BaseModel):
    """Configure a rate limit for an authenticated token."""

    model_config = ConfigDict(extra="forbid")

    requests_per_minute: int
    burst: int = 0
    scope: str = "token"


class UpstreamRateLimit(BaseModel):
    """Configure a rate limit for a named upstream."""

    model_config = ConfigDict(extra="forbid")

    upstream: str
    requests_per_minute: int
    burst: int = 0
    timeout_seconds: float = 15.0


class RateLimitConfig(BaseModel):
    """Collect per-token and per-upstream rate limits."""

    model_config = ConfigDict(extra="forbid")

    per_token: list[TokenRateLimit] = []
    per_upstream: list[UpstreamRateLimit] = []

    @classmethod
    def build(cls, data: dict) -> "RateLimitConfig":
        """Validate a raw rate_limits mapping."""
        return cls.model_validate(data)
