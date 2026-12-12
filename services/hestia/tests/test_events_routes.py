from unittest.mock import AsyncMock, patch


def test_events_route_registered():
    from src.main import app

    assert "/api/v1/events" in {r.path for r in app.routes}


def _payload(count: int = 2):
    return {
        "events": [
            {"type": "page_view", "page": f"/page-{index}"} for index in range(count)
        ]
    }


def test_ingest_events_returns_accepted(client, admin_headers):
    with patch("src.main.push_events", new=AsyncMock(return_value=True)):
        response = client.post(
            "/api/v1/events",
            json=_payload(),
            headers=admin_headers,
        )

    assert response.status_code == 200
    assert response.json() == {"accepted": 2, "rejected": 0}


def test_ingest_events_fails_soft_reports_rejected(client, admin_headers):
    with patch("src.main.push_events", new=AsyncMock(return_value=False)):
        response = client.post(
            "/api/v1/events",
            json=_payload(),
            headers=admin_headers,
        )

    assert response.status_code == 200
    assert response.json() == {"accepted": 0, "rejected": 2}


def test_ingest_events_empty_batch_422(client, admin_headers):
    response = client.post(
        "/api/v1/events",
        json={"events": []},
        headers=admin_headers,
    )

    assert response.status_code == 422
