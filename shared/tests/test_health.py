from health import (
    CheckStatus,
    DependencyStatus,
    HealthResponse,
    HealthStatus,
    LivenessPayload,
    ReadinessPayload,
    build_health,
    dependency,
)


def test_status_enum_values():
    assert HealthStatus.OK.value == "ok"
    assert HealthStatus.DEGRADED.value == "degraded"
    assert HealthStatus.UNAVAILABLE.value == "unavailable"
    assert CheckStatus.OK.value == "ok"
    assert CheckStatus.FAIL.value == "fail"


def test_dependency_helper_ok():
    d = dependency("clio", True, latency_ms=5.0)

    assert d.status == CheckStatus.OK
    assert d.name == "clio"
    assert d.latency_ms == 5.0


def test_dependency_helper_fail():
    d = dependency("clio", False, detail="timeout")

    assert d.status == CheckStatus.FAIL
    assert d.detail == "timeout"


def test_build_health_all_ok():
    response = build_health("hestia")

    assert response.status == HealthStatus.OK
    assert response.service == "hestia"
    assert response.readiness.status == HealthStatus.OK
    assert response.liveness.status == HealthStatus.OK
    assert response.readiness.dependencies == []


def test_build_health_degraded_when_dependency_fails():
    response = build_health("hestia", dependencies=[dependency("clio", False)])

    assert response.status == HealthStatus.DEGRADED
    assert response.readiness.status == HealthStatus.DEGRADED
    assert response.liveness.status == HealthStatus.OK


def test_build_health_ok_when_all_deps_ok():
    response = build_health(
        "hestia",
        dependencies=[dependency("clio", True), dependency("other", True)],
    )

    assert response.status == HealthStatus.OK
    assert response.readiness.status == HealthStatus.OK


def test_build_health_force_unavailable():
    response = build_health("hestia", force_unavailable=True)

    assert response.status == HealthStatus.UNAVAILABLE
    assert response.liveness.status == HealthStatus.UNAVAILABLE
    assert response.readiness.status == HealthStatus.UNAVAILABLE


def test_force_unavailable_overrides_deps():
    response = build_health(
        "x",
        dependencies=[dependency("dep", True)],
        force_unavailable=True,
    )

    assert response.status == HealthStatus.UNAVAILABLE


def test_serialization_uses_enum_values():
    d = build_health("hestia").model_dump()

    assert isinstance(d["status"], str)
    assert d["status"] == "ok"
    assert d["readiness"]["status"] == "ok"
    assert d["service"] == "hestia"


def test_version_and_uptime_passthrough():
    response = build_health("x", version="abc123", uptime_seconds=12.5)

    assert response.version == "abc123"
    assert response.uptime_seconds == 12.5


def test_readiness_dependencies_populated():
    deps = [dependency("a", True), dependency("b", False)]
    response = build_health("x", dependencies=deps)

    assert len(response.readiness.dependencies) == 2
    assert response.status == HealthStatus.DEGRADED
