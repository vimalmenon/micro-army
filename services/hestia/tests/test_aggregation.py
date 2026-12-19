"""Test retro aggregation in services/hestia/src/retro.py, not services/retro."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import retro
from config import settings
from src import main


@pytest.fixture
def clio_put_item():
    with patch.object(
        main.clio_client,
        "put_item",
        new=AsyncMock(return_value={"id": "retro-2026-12-18", "title": "Retro"}),
    ) as put:
        yield put


@pytest.fixture
def dynamo_svc_client():
    get = AsyncMock(return_value={"item": {"id": "x"}})
    post = AsyncMock(return_value={"item": {"id": "x"}})
    yield SimpleNamespace(get=get, post=post, scan=AsyncMock(return_value={"items": []}))


@pytest.fixture
def upstream_http():
    get = AsyncMock(
        return_value=SimpleNamespace(status_code=200, json=lambda: {"ok": True})
    )
    post = AsyncMock(
        return_value=SimpleNamespace(status_code=200, json=lambda: {"ok": True})
    )
    yield SimpleNamespace(get=get, post=post)


@pytest.fixture
def retro_api_key(monkeypatch):
    monkeypatch.setenv("HESTIA_API_KEY", "aggregation-secret")
    return "aggregation-secret"


class TestAggregationModuleImports:
    def test_imports_retro_aggregation_entry_point(self):
        assert callable(retro.build_retro_report)
        assert callable(retro.run_retro_daily)
        assert callable(retro.compute_duration_stats)

    def test_fixtures_are_asyncmock_based(
        self, clio_put_item, dynamo_svc_client, upstream_http
    ):
        assert isinstance(clio_put_item, AsyncMock)
        assert isinstance(dynamo_svc_client.get, AsyncMock)
        assert isinstance(dynamo_svc_client.post, AsyncMock)
        assert isinstance(dynamo_svc_client.scan, AsyncMock)
        assert isinstance(upstream_http.get, AsyncMock)
        assert isinstance(upstream_http.post, AsyncMock)


class TestAggregationFixturesDriveRetroDaily:
    def test_run_retro_daily_with_asyncmock_fetchers(self, retro_api_key, upstream_http):
        fetch_issues = AsyncMock(
            return_value=[
                {"identifier": "COM-1", "grooming_completed_at": "2026-12-18T10:00:00Z"}
            ]
        )
        fetch_history = AsyncMock(return_value=[])
        fetch_comments = AsyncMock(return_value=[])

        result = asyncio.run(
            retro.run_retro_daily(
                api_key=retro_api_key,
                day="2026-12-18",
                fetch_issues=fetch_issues,
                fetch_history=fetch_history,
                fetch_comments=fetch_comments,
            )
        )

        assert result["groomed"] == 1
        assert result["completed"] == 0
        assert result["no_data"] is False
        fetch_issues.assert_awaited_once()
        fetch_history.assert_awaited_once()
        fetch_comments.assert_awaited_once()

    def test_clio_put_item_fixture_awaits_put_item(self, clio_put_item):
        created = asyncio.run(
            main.clio_client.put_item("retro", "retro-2026-12-18", title="Retro")
        )

        assert created["id"] == "retro-2026-12-18"
        clio_put_item.assert_awaited_once_with("retro", "retro-2026-12-18", title="Retro")

    def test_dynamo_svc_fixture_supports_async_scan(self, dynamo_svc_client):
        result = asyncio.run(dynamo_svc_client.scan())

        assert result == {"items": []}
        dynamo_svc_client.scan.assert_awaited_once()

    def test_upstream_http_fixture_supports_async_get(self, upstream_http):
        resp = asyncio.run(upstream_http.get("http://upstream"))

        assert resp.status_code == 200
        upstream_http.get.assert_awaited_once_with("http://upstream")
