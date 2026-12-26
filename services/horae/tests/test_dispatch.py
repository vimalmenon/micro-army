import asyncio
from unittest.mock import AsyncMock, patch

import dispatch
import httpx
import pytest


def _fake_client(response: httpx.Response, requests: list[httpx.Request] | None = None):
    def handle_request(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        return response

    transport = httpx.MockTransport(handle_request)
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real(*args, **kwargs)

    return factory


def test_resolve_target_http_allowlisted() -> None:
    target = "http://hermes.microservices.svc.cluster.local:8000/send-html"
    assert dispatch.resolve_target("http", target) == ("POST", target, {})


def test_resolve_target_http_rejected() -> None:
    with pytest.raises(ValueError):
        dispatch.resolve_target("http", "http://evil.example/x")


def test_resolve_target_service_command(monkeypatch) -> None:
    monkeypatch.setattr("dispatch.settings.hestia_api_key", "secret")
    assert dispatch.resolve_target("service_command", "classify_story_features") == (
        "POST",
        "http://hestia.microservices.svc.cluster.local:8000/api/v1/internal/story-features/classify",
        {"X-API-Key": "secret"},
    )


def test_resolve_target_service_command_unwired() -> None:
    with pytest.raises(ValueError):
        dispatch.resolve_target("service_command", "bogus_command")


def test_resolve_target_new_service_commands(monkeypatch) -> None:
    monkeypatch.setattr("dispatch.settings.hestia_api_key", "secret")
    for command, path in (
        ("scope_drift_report", "/api/v1/internal/scope-drift"),
        ("scope_profile_health", "/api/v1/internal/scope-profile-health"),
        ("backlog_cleanup_report", "/api/v1/internal/backlog-cleanup"),
    ):
        assert dispatch.resolve_target("service_command", command) == (
            "POST",
            f"http://hestia.microservices.svc.cluster.local:8000{path}",
            {"X-API-Key": "secret"},
        )


def test_resolve_target_new_k8s_service_commands(monkeypatch) -> None:
    base_url = "http://hestia.microservices.svc.cluster.local:8000"
    monkeypatch.setattr("dispatch.settings.hestia_svc_url", base_url)
    monkeypatch.setattr("dispatch.settings.hestia_api_key", "secret")
    for command, method, path in (
        ("grooming_pass", "POST", "/internal/grooming/pass"),
        ("oracle_parameter_review", "POST", "/api/v1/internal/oracle-parameter-review"),
        (
            "scope_allocation_proposal",
            "POST",
            "/api/v1/internal/scope-allocation-proposal",
        ),
        ("code_analysis_sweep", "POST", "/api/v1/internal/code-analysis/sweep"),
        ("qa_feature_scan", "POST", "/api/v1/internal/qa/analyze"),
        ("site_review_home", "POST", "/api/v1/internal/site-review-home"),
        ("site_review_vimalmenon", "POST", "/api/v1/internal/site-review-vimalmenon"),
        ("suggest_next_refresh", "POST", "/api/v1/internal/suggest-next-refresh"),
        ("ux_story_generator", "POST", "/api/v1/internal/ux-story-generator"),
        ("daily_digest", "POST", "/api/v1/digest/generate"),
        (
            "agent_lessons_digest",
            "POST",
            "/api/v1/internal/agent-lessons/digest",
        ),
        (
            "agent_self_improvement_daily",
            "POST",
            "/api/v1/internal/agent-self-improvement/daily",
        ),
        (
            "agent_self_improvement_alerts",
            "POST",
            "/api/v1/internal/agent-self-improvement/alerts/check",
        ),
        ("health_alert_check", "POST", "/api/v1/self-health/check"),
        ("story_finisher", "POST", "/api/v1/internal/in-progress-refresh"),
        ("ai_po_digest", "POST", "/po/digest"),
        ("weight_check_reminder", "POST", "/api/v1/internal/weight-check"),
        ("weekly_backup_check", "GET", "/api/v1/backups/status"),
    ):
        assert dispatch.resolve_target("service_command", command) == (
            method,
            f"{base_url}{path}",
            {"X-API-Key": "secret"},
        )


def test_resolve_target_mnemosyne_backup_not_wired() -> None:
    for command in ("mnemosyne_backup", "mnemosyne_restore_check"):
        with pytest.raises(ValueError, match=f"service command not wired: {command}"):
            dispatch.resolve_target("service_command", command)


@pytest.mark.parametrize(
    ("target", "timeout"),
    [("code_analysis_sweep", 660.0), ("qa_feature_scan", 300.0), ("classify_story_features", 60.0)],
)
def test_run_dispatch_uses_target_timeout(target, timeout) -> None:
    job = {"target_type": "service_command", "target": target}
    with patch("dispatch.httpx.AsyncClient") as client:
        client.return_value.__aenter__.return_value.request = AsyncMock(
            return_value=httpx.Response(200, json={})
        )
        result = asyncio.run(dispatch.run_dispatch(job))

    assert result["status"] == "success"
    client.assert_called_once_with(timeout=timeout)


def test_resolve_target_unknown_type() -> None:
    with pytest.raises(ValueError):
        dispatch.resolve_target("bogus", "x")


def _job() -> dict:
    return {
        "target_type": "service_command",
        "target": "classify_story_features",
        "name": "story-classifier",
    }


def test_run_dispatch_success() -> None:
    response = httpx.Response(200, json={"classified": 3})
    with patch("dispatch.httpx.AsyncClient", side_effect=_fake_client(response)):
        result = asyncio.run(dispatch.run_dispatch(_job()))
    assert result["status"] == "success"
    assert result["body"]["classified"] == 3
    assert "duration_ms" in result
    assert result["error"] is None


def test_run_dispatch_scope_allocation_proposal_only(monkeypatch) -> None:
    base_url = "http://hestia.example"
    monkeypatch.setattr("dispatch.settings.hestia_svc_url", base_url)
    job = {
        "name": "scope-allocation-proposal",
        "target_type": "service_command",
        "target": "scope_allocation_proposal",
    }
    body = {"proposals": []}
    requests: list[httpx.Request] = []
    response = httpx.Response(200, json=body)
    with patch(
        "dispatch.httpx.AsyncClient", side_effect=_fake_client(response, requests)
    ):
        result = asyncio.run(dispatch.run_dispatch(job))

    assert len(requests) == 1
    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == f"{base_url}/api/v1/internal/scope-allocation-proposal"
    assert "/apply" not in request.url.path
    assert "set_allocations" not in request.url.path
    assert request.content == b""
    assert result["status"] == "success"
    assert result["body"] == body


def test_run_dispatch_http_error() -> None:
    response = httpx.Response(500)
    with patch("dispatch.httpx.AsyncClient", side_effect=_fake_client(response)):
        result = asyncio.run(dispatch.run_dispatch(_job()))
    assert result["status"] == "failed"
    assert result["body"] is None
    assert "500" in result["error"]


def test_run_dispatch_connect_error() -> None:
    with patch("dispatch.httpx.AsyncClient", side_effect=httpx.ConnectError("boom")):
        result = asyncio.run(dispatch.run_dispatch(_job()))
    assert result["status"] == "failed"
    assert result["error"] == "boom"


def test_record_run() -> None:
    with patch(
        "dispatch.update_job", new=AsyncMock(return_value={"last_run_at": "ts"})
    ) as up:
        result = asyncio.run(dispatch.record_run("story-classifier", "success", 42))
    assert result["last_run_at"] == "ts"
    up.assert_awaited_once()
