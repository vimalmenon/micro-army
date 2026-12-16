from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from config import settings

PATH = "/internal/grooming/pass"


@pytest.fixture(autouse=True)
def configure_internal_key(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "internal-secret")


@pytest.fixture
def internal_headers():
    return {"X-API-Key": "internal-secret"}


def test_grooming_route_registration(app):
    route = next(route for route in app.routes if route.path == PATH)
    assert route.methods == {"POST"}
    assert route.tags == ["internal"]
    assert not any(route.path == f"/api/v1{PATH}" for route in app.routes)


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong-key"}])
def test_grooming_requires_internal_key(client, headers):
    with patch("src.main.run_grooming_pass", new_callable=AsyncMock) as run:
        assert client.post(PATH, headers=headers).status_code == 401
    run.assert_not_awaited()


def test_grooming_rejects_admin_token_alone(client, admin_headers):
    assert client.post(PATH, headers=admin_headers).status_code == 401


def test_grooming_success(client, internal_headers):
    result = {
        "total": 2,
        "flagged": 0,
        "groomed": 0,
        "unchanged": 0,
        "blocked": 1,
        "errors": 0,
        "skipped": 1,
        "results": [
            {
                "identifier": "COM-997",
                "title": "Grooming",
                "previous_state": "Todo",
                "new_state": "Blocked",
                "decision": "blocked",
                "reason": "needs clarification: Which screen?",
                "small": False,
                "questions": ["Which screen?"],
                "error": None,
            }
        ],
    }
    with patch("src.main.run_grooming_pass", new=AsyncMock(return_value=result)) as run:
        response = client.post(PATH, headers=internal_headers)
    run.assert_awaited_once_with()
    assert response.status_code == 200
    assert response.json() == result


@pytest.mark.parametrize(
    "error", [UpstreamError("upstream down"), RuntimeError("unexpected")]
)
def test_grooming_failure_returns_bad_gateway(client, internal_headers, error):
    with patch("src.main.run_grooming_pass", new=AsyncMock(side_effect=error)):
        response = client.post(PATH, headers=internal_headers)
    assert response.status_code == 502
    assert response.json() == {"detail": str(error)}
