from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from config import settings

STAGE_COUNT_PATH = "/leads/stage-count"


@pytest.fixture
def upstream():
    response = MagicMock(status_code=200)
    response.json.return_value = {
        "counts": {
            "discovery": 3,
            "contacted": 1,
            "qualified": 0,
            "won": 0,
            "not_interested": 0,
        },
        "total": 4,
    }
    get = AsyncMock(return_value=response)
    with patch("src.main.httpx.AsyncClient") as async_client:
        async_client.return_value.__aenter__.return_value.get = get
        yield get, response


def test_stage_count_route_registered_before_lead_id(app):
    paths = [route.path for route in app.routes]
    index = paths.index(STAGE_COUNT_PATH)
    assert index < paths.index("/leads/{lead_id}")
    assert "/leads" in paths
    route = app.routes[index]
    assert "GET" in route.methods
    assert route.endpoint.__name__ == "lead_stage_counts"


def test_stage_count_requires_authentication(client, _cognito_configured, headers):
    with patch("src.main.httpx.AsyncClient") as async_client:
        assert client.get(STAGE_COUNT_PATH).status_code == 401
        assert client.get(STAGE_COUNT_PATH, headers=headers).status_code == 401

    async_client.assert_not_called()


def test_stage_count_rejects_non_admin(client, non_admin_headers):
    with patch("src.main.httpx.AsyncClient") as async_client:
        assert (
            client.get(STAGE_COUNT_PATH, headers=non_admin_headers).status_code == 403
        )

    async_client.assert_not_called()


def test_stage_count_proxies_to_pythia_for_admin(client, admin_headers, upstream):
    get, upstream_response = upstream
    response = client.get(STAGE_COUNT_PATH, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == upstream_response.json.return_value
    get.assert_awaited_once()
    assert get.await_args.args[0] == f"{settings.pythia_svc_url.rstrip('/')}{STAGE_COUNT_PATH}"
    assert get.await_args.kwargs["params"] == {"limit": 1000}
    assert get.await_args.kwargs["headers"]["X-Correlation-ID"]
    upstream_response.json.assert_called_once_with()


def test_stage_count_forwards_custom_limit(client, admin_headers, upstream):
    get, _ = upstream
    response = client.get(f"{STAGE_COUNT_PATH}?limit=25", headers=admin_headers)

    assert response.status_code == 200
    get.assert_awaited_once()
    assert get.await_args.args[0] == f"{settings.pythia_svc_url.rstrip('/')}{STAGE_COUNT_PATH}"
    assert get.await_args.kwargs["params"] == {"limit": 25}
    assert get.await_args.kwargs["headers"]["X-Correlation-ID"]


def test_stage_count_preserves_upstream_error_status(client, admin_headers, upstream):
    _, upstream_response = upstream
    upstream_response.status_code = 502
    upstream_response.json.return_value = {"detail": "pythia down"}
    response = client.get(STAGE_COUNT_PATH, headers=admin_headers)

    assert response.status_code == 502
    assert response.json() == {"detail": "pythia down"}


def test_stage_count_not_shadowed_by_lead_id_handler(client, admin_headers, upstream):
    get, _ = upstream
    response = client.get(STAGE_COUNT_PATH, headers=admin_headers)

    assert response.status_code == 200
    assert get.await_args.kwargs["params"] == {"limit": 1000}
