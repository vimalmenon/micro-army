import asyncio
from unittest.mock import AsyncMock, patch

import sophia_routes
from athena_client import UpstreamError

BURNDOWN_WITH_ETA = {
    "start": "2026-12-18",
    "end": "2026-12-31",
    "total": 10,
    "remaining": 7,
    "completed": 3,
    "points": [
        {
            "date": "2026-12-18",
            "remaining": 7,
            "ideal": 10.0,
            "created": 10,
            "finished": 3,
        }
    ],
    "empty": False,
    "projected_days_to_finish": 7,
    "projected_finish_date": "2026-12-25",
    "rate_basis": "last_7_days",
}


def test_po_burndown_route_includes_eta_fields(client, admin_headers):
    payload = BURNDOWN_WITH_ETA
    with patch("sophia_routes.burn_down", new=AsyncMock(return_value=payload)) as burn:
        response = client.get("/po/burndown", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert data == payload
    assert data["projected_days_to_finish"] == 7
    assert data["projected_finish_date"] == "2026-12-25"
    assert data["rate_basis"] == "last_7_days"
    burn.assert_awaited_once_with()


def test_po_burndown_route_returns_null_eta_fields_when_absent(client, admin_headers):
    payload = BURNDOWN_WITH_ETA.copy()
    del payload["projected_days_to_finish"]
    del payload["projected_finish_date"]
    del payload["rate_basis"]
    with patch("sophia_routes.burn_down", new=AsyncMock(return_value=payload)):
        response = client.get("/po/burndown", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert data.pop("projected_days_to_finish") is None
    assert data.pop("projected_finish_date") is None
    assert data.pop("rate_basis") is None
    assert data == payload


def test_po_burndown_route_returns_burn_down_result_unchanged():
    payload = BURNDOWN_WITH_ETA
    with patch("sophia_routes.burn_down", new=AsyncMock(return_value=payload)):
        result = asyncio.run(sophia_routes.po_burndown())
    assert result == payload
    assert result is payload


def test_po_burndown_route_preserves_upstream_error_handling(client, admin_headers):
    with patch(
        "sophia_routes.burn_down",
        new=AsyncMock(side_effect=UpstreamError("Clio unavailable")),
    ):
        response = client.get("/po/burndown", headers=admin_headers)
    assert response.status_code == 502
    assert response.json() == {"detail": "Clio unavailable"}


def test_po_burndown_route_forwards_start(client, admin_headers):
    payload = BURNDOWN_WITH_ETA
    with patch("sophia_routes.burn_down", new=AsyncMock(return_value=payload)) as burn:
        response = client.get("/po/burndown?start=2026-12-18", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == payload
    burn.assert_awaited_once_with(start="2026-12-18")


def test_po_burndown_route_rejects_invalid_start(client, admin_headers):
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        response = client.get("/po/burndown?start=not-a-date", headers=admin_headers)
    assert response.status_code == 422
    assert response.json() == {
        "detail": "invalid start date: expected ISO date YYYY-MM-DD"
    }
