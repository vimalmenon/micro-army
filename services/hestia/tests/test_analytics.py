import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import auth.dependencies as auth_deps
import metrics_dashboard as md
import pytest
from analytics_models import AnalyticsResponse
from fastapi import HTTPException
from src import main
from src.auth.cognito import CognitoClaims

ANALYTICS_PATH = "/api/v1/analytics"


def test_aggregate_leads_per_month_groups_sorted_and_ignores_invalid():
    leads = [
        {"seen_at": "2026-10-01T10:00:00Z"},
        {"seen_at": "2026-10-15T10:00:00Z"},
        {"seen_at": "2026-11-02T10:00:00Z", "created_at": "2026-10-31T23:00:00Z"},
        {"seen_at": "", "created_at": "2026-09-10T10:00:00Z"},
        {"seen_at": "2026x10"},
        {"seen_at": "2026-1"},
        {"seen_at": ""},
        {"seen_at": 202610},
        {},
        None,
    ]

    assert md.aggregate_leads_per_month(leads) == [
        {"month": "2026-09", "count": 1},
        {"month": "2026-10", "count": 2},
        {"month": "2026-11", "count": 1},
    ]


def test_average_lead_response_hours():
    pending = {
        "seen_at": "2026-12-01T10:00:00Z",
        "history": [{"state": "pending", "at": "2026-12-01T10:30:00Z"}],
    }
    malformed = {
        "seen_at": "invalid",
        "history": [{"state": "contacted", "at": "2026-12-01T12:30:00Z"}],
    }
    leads = [
        {
            "seen_at": "2026-12-01T10:00:00+00:00",
            "history": [
                {"state": "contacted", "at": "2026-12-01T14:00:00+00:00"},
                None,
                {"state": "contacted", "at": 123},
                {"state": "contacted", "at": "invalid"},
                {"state": "contacted", "at": "2026-12-01T12:30:00"},
            ],
        },
        {
            "seen_at": "2026-12-02T00:00:00Z",
            "history": [{"state": "contacted", "at": "2026-12-02T01:00:00Z"}],
        },
        pending,
        malformed,
        {"seen_at": "2026-12-01T10:00:00Z", "history": "invalid"},
        {
            "seen_at": "2026-12-01T10:00:00Z",
            "history": [
                {"state": "contacted", "at": "2026-12-01T09:00:00Z"},
                {"state": "contacted", "at": "2026-12-01T11:00:00Z"},
            ],
        },
        None,
    ]

    assert md.average_lead_response_hours(leads) == 1.75
    assert md.average_lead_response_hours([pending]) is None
    assert md.average_lead_response_hours([malformed]) is None


def test_parse_prometheus_scalar():
    assert md._parse_prometheus_scalar([{"value": [100, "0.25"]}]) == 0.25
    assert md._parse_prometheus_scalar([]) is None
    assert md._parse_prometheus_scalar([{"value": [100]}]) is None
    assert md._parse_prometheus_scalar([{"value": ["bad", "x"]}]) is None
    assert md._parse_prometheus_scalar([{"value": [100, "NaN"]}]) is None


@pytest.fixture
def upstreams(monkeypatch):
    mocks = {
        "leads": AsyncMock(
            return_value=[
                {
                    "seen_at": "2026-12-02T00:00:00Z",
                    "history": [{"state": "contacted", "at": "2026-12-02T01:00:00Z"}],
                },
                {"created_at": "2026-11-01T12:00:00Z"},
            ]
        ),
        "response_time": AsyncMock(
            return_value=[{"metric": {}, "value": [100, "0.25"]}]
        ),
        "portfolio": AsyncMock(return_value=SimpleNamespace(total_value=1234.567)),
    }
    monkeypatch.setattr(md, "query_items", mocks["leads"])
    monkeypatch.setattr(md, "query", mocks["response_time"])
    monkeypatch.setattr(md, "get_portfolio", mocks["portfolio"])
    return mocks


@pytest.fixture
def analytics_payload():
    return {
        "leads_per_month": [
            {"month": "2026-11", "count": 1},
            {"month": "2026-12", "count": 1},
        ],
        "response_time_ms": 250.0,
        "lead_response_time_hours": 1.0,
        "portfolio_value": 1234.57,
        "portfolio_currency": "EUR",
        "generated_at": "2026-12-17T00:00:00+00:00",
        "degraded": [],
    }


def test_build_analytics_success(upstreams, analytics_payload):
    result = asyncio.run(md.build_analytics())

    assert datetime.fromisoformat(result["generated_at"]).utcoffset() == timedelta(0)
    assert result == {**analytics_payload, "generated_at": result["generated_at"]}
    upstreams["leads"].assert_awaited_once_with("CA#Lead")
    upstreams["response_time"].assert_awaited_once_with(md.PYTHIA_LATENCY_PROMQL)


def test_build_analytics_dict_portfolio(upstreams):
    upstreams["portfolio"].return_value = {"total_value": 99.999, "currency": "USD"}

    result = asyncio.run(md.build_analytics())

    assert result["portfolio_value"] == 100.0
    assert result["portfolio_currency"] == "USD"


@pytest.mark.parametrize(
    "failed_sources",
    [
        ("leads",),
        ("response_time",),
        ("portfolio",),
        ("leads", "response_time", "portfolio"),
    ],
)
def test_build_analytics_fail_soft(
    upstreams, analytics_payload, caplog, failed_sources
):
    failures = {
        "leads": ("clio down", "analytics leads query failed"),
        "response_time": ("prom down", "analytics response-time query failed"),
        "portfolio": ("yf down", "analytics portfolio fetch failed"),
    }
    for source in failed_sources:
        upstreams[source].side_effect = RuntimeError(failures[source][0])

    with caplog.at_level(logging.ERROR, logger="metrics_dashboard"):
        result = asyncio.run(md.build_analytics())

    assert result["generated_at"]
    expected = {
        **analytics_payload,
        "generated_at": result["generated_at"],
        "degraded": list(failed_sources),
    }
    if "leads" in failed_sources:
        expected.update(leads_per_month=[], lead_response_time_hours=None)
    if "response_time" in failed_sources:
        expected["response_time_ms"] = None
    if "portfolio" in failed_sources:
        expected["portfolio_value"] = None
    assert result == expected
    for source in failed_sources:
        error, message = failures[source]
        assert f"{message}: {error}" in caplog.messages


def test_analytics_endpoint_requires_admin(
    client, _cognito_configured, non_admin_headers, request, analytics_payload
):
    with patch(
        "src.main.build_analytics", new=AsyncMock(return_value=analytics_payload)
    ) as build:
        assert client.get(ANALYTICS_PATH).status_code == 401
        assert client.get(ANALYTICS_PATH, headers=non_admin_headers).status_code == 403
        # Both auth fixtures patch the same verifier; install the admin mock last.
        admin_headers = request.getfixturevalue("admin_headers")
        response = client.get(ANALYTICS_PATH, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == analytics_payload
    build.assert_awaited_once_with()


def test_analytics_endpoint_payload_shape(client, admin_headers, analytics_payload):
    payload = {**analytics_payload, "portfolio_value": None, "degraded": ["portfolio"]}
    with patch("src.main.build_analytics", new=AsyncMock(return_value=payload)):
        response = client.get(ANALYTICS_PATH, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == payload


def test_analytics_handler_returns_response_model(analytics_payload):
    with patch(
        "src.main.build_analytics", new=AsyncMock(return_value=analytics_payload)
    ):
        result = asyncio.run(main.analytics())

    assert isinstance(result, AnalyticsResponse)
    assert result.generated_at == analytics_payload["generated_at"]
    assert result.portfolio_value == 1234.57
    assert [lead.model_dump() for lead in result.leads_per_month] == analytics_payload[
        "leads_per_month"
    ]
    assert result.model_dump() == analytics_payload


def test_require_admin_raises_401_for_missing_credentials(monkeypatch):
    monkeypatch.setattr(auth_deps.settings, "cognito_user_pool_id", "pool")
    monkeypatch.setattr(auth_deps.settings, "cognito_app_client_id", "client")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_deps.require_admin(None))

    assert exc.value.status_code == 401
    assert "Not authenticated" in exc.value.detail


def test_require_admin_raises_403_for_non_admin_claims(monkeypatch):
    monkeypatch.setattr(auth_deps.settings, "cognito_user_pool_id", "pool")
    monkeypatch.setattr(auth_deps.settings, "cognito_app_client_id", "client")
    monkeypatch.setattr(auth_deps.settings, "cognito_admin_group_name", "Admin")
    monkeypatch.setattr(
        auth_deps.verifier,
        "verify",
        AsyncMock(return_value=CognitoClaims(sub="user-1", cognito_groups=["Users"])),
    )
    credentials = SimpleNamespace(credentials="token-123")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(auth_deps.require_admin(credentials))

    assert exc.value.status_code == 403
    assert "Admin access required" in exc.value.detail


def test_require_admin_returns_claims_for_admin(monkeypatch):
    monkeypatch.setattr(auth_deps.settings, "cognito_user_pool_id", "pool")
    monkeypatch.setattr(auth_deps.settings, "cognito_app_client_id", "client")
    monkeypatch.setattr(auth_deps.settings, "cognito_admin_group_name", "Admin")
    claims = CognitoClaims(sub="admin-1", cognito_groups=["Admin"])
    verify = AsyncMock(return_value=claims)
    monkeypatch.setattr(auth_deps.verifier, "verify", verify)

    result = asyncio.run(
        auth_deps.require_admin(SimpleNamespace(credentials="token-123"))
    )

    assert result is claims
    verify.assert_awaited_once_with("token-123")
