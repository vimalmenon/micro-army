from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from src.main import app, count_leads_by_stage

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


def test_stage_count_empty_zero_fills_known_stages():
    with patch("src.main.list_leads", new_callable=AsyncMock) as list_leads:
        list_leads.return_value = []
        response = TestClient(app).get("/leads/stage-count")

    assert response.status_code == 200
    assert response.json() == {"counts": EMPTY_COUNTS, "total": 0}
    list_leads.assert_awaited_once_with(limit=1000)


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
    list_leads.assert_awaited_once_with(limit=25)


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
