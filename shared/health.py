"""Canonical health-check contract for all microservices.

This replaces divergent local contracts that reported either ``healthy`` or
``ok`` and provides consistent liveness, readiness, dependency, and degraded
state semantics.

Status semantics:
| Status       | Meaning |
|--------------|---------|
| ``ok``       | Process alive, all dependencies healthy, can serve. |
| ``degraded`` | Process alive and serving, but at least one dependency failed. |
| ``unavailable`` | Cannot serve due to liveness failure or a critical dependency down. |

Liveness is process-level and does not check dependencies. Readiness reflects
whether the service can serve traffic and does check dependencies. Aggregators
such as the COM-297 overview should key off ``status`` and ``readiness``.
"""

import enum

from pydantic import BaseModel, ConfigDict


# ok: alive and serving; degraded: serving with failed dependencies;
# unavailable: cannot serve due to liveness failure or a critical dependency.
class HealthStatus(str, enum.Enum):
    OK = "ok"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class CheckStatus(str, enum.Enum):
    OK = "ok"
    FAIL = "fail"


class DependencyStatus(BaseModel):
    name: str
    status: CheckStatus
    latency_ms: float | None = None
    detail: str | None = None


class LivenessPayload(BaseModel):
    """Cheap 'is the process alive' payload."""

    status: HealthStatus = HealthStatus.OK


class ReadinessPayload(BaseModel):
    """'can it serve traffic right now' — reflects dependencies."""

    status: HealthStatus = HealthStatus.OK
    dependencies: list[DependencyStatus] = []


class HealthResponse(BaseModel):
    """Canonical /health contract every service must conform to."""

    service: str
    status: HealthStatus = HealthStatus.OK
    version: str = ""
    uptime_seconds: float | None = None
    liveness: LivenessPayload = LivenessPayload()
    readiness: ReadinessPayload = ReadinessPayload()

    model_config = ConfigDict(use_enum_values=True)


def dependency(
    name: str,
    ok: bool,
    latency_ms: float | None = None,
    detail: str | None = None,
) -> DependencyStatus:
    return DependencyStatus(
        name=name,
        status=CheckStatus.OK if ok else CheckStatus.FAIL,
        latency_ms=latency_ms,
        detail=detail,
    )


def build_health(
    service: str,
    dependencies: list[DependencyStatus] | None = None,
    version: str = "",
    uptime_seconds: float | None = None,
    force_unavailable: bool = False,
) -> HealthResponse:
    """Assemble a canonical HealthResponse.

    Liveness is OK unless ``force_unavailable`` is set. Readiness is
    UNAVAILABLE when forced unavailable, DEGRADED when any dependency fails,
    and otherwise OK. Overall status mirrors readiness status.
    """

    deps = dependencies or []

    if force_unavailable:
        status = HealthStatus.UNAVAILABLE
        liveness = LivenessPayload(status=status)
        readiness = ReadinessPayload(status=status, dependencies=deps)
    else:
        any_fail = any(item.status == CheckStatus.FAIL for item in deps)
        readiness_status = HealthStatus.DEGRADED if any_fail else HealthStatus.OK
        liveness = LivenessPayload(status=HealthStatus.OK)
        readiness = ReadinessPayload(
            status=readiness_status,
            dependencies=deps,
        )
        status = readiness_status

    return HealthResponse(
        service=service,
        status=status,
        version=version,
        uptime_seconds=uptime_seconds,
        liveness=liveness,
        readiness=readiness,
    )
