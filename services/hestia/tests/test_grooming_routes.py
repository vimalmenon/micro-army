from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from config import settings

PASS_PATH = "/internal/grooming/pass"
SPLIT_PATH = "/internal/grooming/split"


@pytest.fixture(
    params=[(PASS_PATH, "run_grooming_pass"), (SPLIT_PATH, "run_split_pass")]
)
def route_mock(request):
    path, function = request.param
    with patch(f"src.main.{function}", new_callable=AsyncMock) as run:
        yield path, run


@pytest.fixture(autouse=True)
def configure_internal_key(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "internal-secret")


@pytest.fixture
def internal_headers():
    return {"X-API-Key": "internal-secret"}


@pytest.mark.parametrize("path", [PASS_PATH, SPLIT_PATH])
def test_grooming_route_registration(app, path):
    route = next(route for route in app.routes if route.path == path)
    assert route.methods == {"POST"}
    assert route.tags == ["internal"]
    assert not any(route.path == f"/api/v1{path}" for route in app.routes)


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong-key"}])
def test_grooming_requires_internal_key(client, headers, route_mock):
    path, run = route_mock
    assert client.post(path, headers=headers).status_code == 401
    run.assert_not_awaited()


def test_grooming_rejects_admin_token_alone(client, admin_headers, route_mock):
    path, run = route_mock
    assert client.post(path, headers=admin_headers).status_code == 401
    run.assert_not_awaited()


def test_grooming_success(client, internal_headers):
    result = {
        "total": 2,
        "flagged": 0,
        "groomed": 0,
        "promoted": 0,
        "unchanged": 0,
        "blocked": 1,
        "errors": 0,
        "skipped": 1,
        "split": {"total": 0, "split": 0, "results": [], "error": None},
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
                "structure_compliant": False,
                "structure_violations": [
                    {
                        "code": "unparented_story",
                        "message": "Story has no parent and no sub-stories.",
                        "field": "sub_stories",
                        "blocking": True,
                    }
                ],
            }
        ],
    }
    with patch("src.main.run_grooming_pass", new=AsyncMock(return_value=result)) as run:
        response = client.post(PASS_PATH, headers=internal_headers)
    run.assert_awaited_once_with()
    assert response.status_code == 200
    assert response.json() == result


@pytest.mark.parametrize(
    "error", [UpstreamError("upstream down"), RuntimeError("unexpected")]
)
def test_grooming_failure_returns_bad_gateway(
    client, internal_headers, error, route_mock
):
    path, run = route_mock
    run.side_effect = error
    response = client.post(path, headers=internal_headers)
    assert response.status_code == 502
    assert response.json() == {"detail": str(error)}


def test_grooming_split_success(client, internal_headers):
    result = {"total": 1, "split": 1, "results": [{"created": ["COM-1141"]}]}
    with patch("src.main.run_split_pass", new=AsyncMock(return_value=result)) as run:
        response = client.post(SPLIT_PATH, headers=internal_headers)
    run.assert_awaited_once_with()
    assert response.status_code == 200
    assert response.json() == {**result, "error": None}
