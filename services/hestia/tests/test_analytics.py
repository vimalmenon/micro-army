import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

import metrics_dashboard as md
from src import main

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
    assert result == {
        **analytics_payload,
        "response_time": analytics_payload["response_time_ms"],
        "generated_at": result["generated_at"],
    }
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
        "response_time": analytics_payload["response_time_ms"],
        "generated_at": result["generated_at"],
        "degraded": list(failed_sources),
    }
    if "leads" in failed_sources:
        expected.update(leads_per_month=[], lead_response_time_hours=None)
    if "response_time" in failed_sources:
        expected["response_time_ms"] = None
        expected["response_time"] = None
    if "portfolio" in failed_sources:
        expected["portfolio_value"] = None
    assert result == expected
    for source in failed_sources:
        error, message = failures[source]
        assert f"{message}: {error}" in caplog.messages
    if "portfolio" in failed_sources:
        assert any(
            record.name == "metrics_dashboard"
            and record.levelno == logging.ERROR
            and "analytics portfolio fetch failed: yf down" in record.getMessage()
            and record.exc_info is not None
            for record in caplog.records
        )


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


def test_analytics_endpoint_coroutine_awaits_async_build_analytics(analytics_payload):
    build = AsyncMock(return_value=analytics_payload)
    with patch.object(main, "build_analytics", new=build):
        response = asyncio.run(main.analytics())

    build.assert_awaited_once_with()
    assert response.model_dump() == analytics_payload


def test_require_admin_raises_401_and_403_for_non_admin(
    _cognito_configured, monkeypatch
):
    from auth.cognito import verifier
    from auth.dependencies import require_admin

    with pytest.raises(HTTPException) as missing:
        asyncio.run(require_admin(None))
    assert missing.value.status_code == 401

    verify = AsyncMock(
        return_value=SimpleNamespace(
            sub="google_user",
            email="someone@gmail.com",
            cognito_groups=[],
            token_use="access",
        )
    )
    monkeypatch.setattr(verifier, "verify", verify)
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer", credentials="non-admin-token"
    )

    with pytest.raises(HTTPException) as forbidden:
        asyncio.run(require_admin(credentials))
    assert forbidden.value.status_code == 403
    assert "Admin access required" in forbidden.value.detail
    verify.assert_awaited_once_with("non-admin-token")

    monkeypatch.setattr(
        verifier, "verify", AsyncMock(side_effect=ValueError("bad token"))
    )
    with pytest.raises(HTTPException) as invalid:
        asyncio.run(require_admin(credentials))
    assert invalid.value.status_code == 401


def test_analytics_endpoint_degrades_gracefully_when_leads_upstream_raises(
    client, admin_headers
):
    query_items = AsyncMock(side_effect=RuntimeError("clio down"))
    query = AsyncMock(return_value=[{"metric": {}, "value": [100, "0.25"]}])
    portfolio = AsyncMock(
        return_value=SimpleNamespace(total_value=12.5, currency="EUR")
    )

    with (
        patch.object(md, "query_items", query_items),
        patch.object(md, "query", query),
        patch.object(md, "get_portfolio", portfolio),
    ):
        response = client.get(ANALYTICS_PATH, headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["leads_per_month"] == []
    assert body["lead_response_time_hours"] is None
    assert body["response_time_ms"] == 250.0
    assert body["portfolio_value"] == 12.5
    assert body["degraded"] == ["leads"]
    assert body["generated_at"]
    query_items.assert_awaited_once_with("CA#Lead")
    query.assert_awaited_once_with(md.PYTHIA_LATENCY_PROMQL)
    portfolio.assert_awaited_once_with()
