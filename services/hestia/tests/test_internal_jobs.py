from unittest.mock import AsyncMock, patch

import pytest

INTERNAL_PATHS = (
    "/api/v1/internal/oracle-po-sync",
    "/api/v1/internal/scope-drift",
    "/api/v1/internal/backlog-cleanup",
)


@pytest.fixture(autouse=True)
def _set_internal_api_key(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "api_key", "test-api-key")


def test_internal_job_routes_registered(app):
    assert set(INTERNAL_PATHS).issubset({route.path for route in app.routes})


@pytest.mark.parametrize(
    ("path", "target"),
    (
        (INTERNAL_PATHS[0], "sync_oracle_po"),
        (INTERNAL_PATHS[1], "run_scope_drift_check"),
        (INTERNAL_PATHS[2], "run_cleanup"),
    ),
)
def test_internal_job_returns_result(client, headers, path, target):
    with patch(f"src.main.{target}", new=AsyncMock(return_value={"dummy": 1})):
        response = client.post(path, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"dummy": 1}


@pytest.mark.parametrize("path", INTERNAL_PATHS)
def test_internal_job_requires_api_key(client, path):
    assert client.post(path).status_code == 401


def test_internal_job_error_returns_502(client, headers):
    with patch(
        "src.main.sync_oracle_po",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        response = client.post(INTERNAL_PATHS[0], headers=headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "boom"
