from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from src.main import app, count_leads_by_stage
from store import LeadStoreError, list_leads

EMPTY_COUNTS = {
    "discovery": 0,
    "contacted": 0,
    "qualified": 0,
    "won": 0,
    "not_interested": 0,
}


def test_stage_count_route_registered_before_lead_id():
    paths = [route.path for route in app.routes]
    index = paths.index("/leads/stage-count")
    assert index < paths.index("/leads/{lead_id}")
    assert app.routes[index].endpoint.__name__ == "get_lead_stage_counts"


@pytest.fixture
def clio_client():
    with patch("store.httpx.AsyncClient") as async_client:
        client = AsyncMock()
        async_client.return_value.__aenter__.return_value = client
        yield client


def test_stage_count_empty_zero_fills_known_stages(clio_client):
    clio_client.post.return_value = httpx.Response(200, json={"items": []})
    with patch("src.main.list_leads", new=AsyncMock(wraps=list_leads)) as scan:
        response = TestClient(app).get("/leads/stage-count")

    assert response.status_code == 200
    assert response.json() == {"counts": EMPTY_COUNTS, "total": 0}
    scan.assert_awaited_once_with(limit=1000, raise_on_error=True)


def test_stage_count_failed_scan_returns_bad_gateway(clio_client):
    clio_client.post.return_value = httpx.Response(503)
    with patch("src.main.get_lead", new_callable=AsyncMock) as get_lead:
        response = TestClient(app).get("/leads/stage-count")

    assert response.status_code == 502
    assert response.json() == {"detail": "Lead store unavailable"}
    get_lead.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_leads_reports_failed_scan(clio_client):
    clio_client.post.return_value = httpx.Response(503)

    with pytest.raises(LeadStoreError, match="503"):
        await list_leads(raise_on_error=True)
    assert await list_leads() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ReadTimeout])
async def test_list_leads_reports_request_failure(clio_client, error_type):
    error = error_type("Clio unreachable")
    clio_client.post.side_effect = error

    with pytest.raises(LeadStoreError) as exc_info:
        await list_leads(raise_on_error=True)
    assert exc_info.value.__cause__ is error
    assert await list_leads() == []


def test_stage_count_counts_populated_and_unknown_stages():
    leads = [
        SimpleNamespace(state=state)
        for state in ("discovery", "discovery", "contacted", "won", "archived")
    ]
    with patch("src.main.list_leads", new_callable=AsyncMock) as list_leads:
        list_leads.return_value = leads
        response = TestClient(app).get("/leads/stage-count?limit=25")

    assert response.status_code == 200
    assert response.json() == {
        "counts": dict(EMPTY_COUNTS, discovery=2, contacted=1, won=1, archived=1),
        "total": 5,
    }
    list_leads.assert_awaited_once_with(limit=25, raise_on_error=True)


def test_count_leads_by_stage_defaults_missing_state_to_discovery():
    counts = count_leads_by_stage(
        [SimpleNamespace(), SimpleNamespace(state="qualified")]
    )

    assert counts == dict(EMPTY_COUNTS, discovery=1, qualified=1)
    assert sum(counts.values()) == 2


def test_stage_count_route_not_shadowed_by_dynamic_lead_id():
    with (
        patch("src.main.get_lead", new_callable=AsyncMock) as get_lead,
        patch("src.main.list_leads", new_callable=AsyncMock, return_value=[]),
    ):
        response = TestClient(app).get("/leads/stage-count")

    assert response.status_code == 200
    get_lead.assert_not_awaited()
