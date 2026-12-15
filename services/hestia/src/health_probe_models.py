"""Pydantic models for declarative synthetic health probes."""

from pydantic import BaseModel

from shared.health import CheckStatus


class DependencyProbe(BaseModel):
    """Configuration for one synthetic dependency probe."""

    name: str
    kind: str = "http"
    url: str
    timeout_seconds: float = 5.0
    critical: bool = True


class HealthProbeConfig(BaseModel):
    """Service-level configuration for scheduled dependency probes."""

    service: str = "hestia"
    interval_seconds: int = 60
    dependencies: list[DependencyProbe] = []


class ProbeResult(BaseModel):
    """Result of one synthetic dependency probe.

    ``failure_state`` is ``"invalid_config"``, ``"timeout"``, ``"error"``, or
    ``None`` when the probe is ok.
    """

    name: str
    status: CheckStatus = CheckStatus.OK
    latency_ms: float | None = None
    error: str | None = None
    failure_state: str | None = None
    checked_at: str = ""
