from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from scope_allocation_job import PROPOSALS_APP
from scope_profiles import DEFAULT_ALLOCATIONS

INTERNAL_PATHS = (
    "/api/v1/internal/oracle-po-sync",
    "/api/v1/internal/scope-drift",
    "/api/v1/internal/backlog-cleanup",
    "/api/v1/internal/scope-allocation-proposal",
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
        (INTERNAL_PATHS[3], "run_allocation_proposal_job"),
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


@pytest.mark.parametrize(
    ("path", "target"),
    (
        (INTERNAL_PATHS[0], "sync_oracle_po"),
        (INTERNAL_PATHS[3], "run_allocation_proposal_job"),
    ),
)
def test_internal_job_error_returns_502(client, headers, path, target):
    with patch(
        f"src.main.{target}",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        response = client.post(path, headers=headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "boom"


def test_internal_scope_allocation_proposal_persists_without_applying(client, headers):
    backlog = [
        {
            "title": "[admin] work",
            "state": "Todo",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    ]
    with patch(
        "scope_allocation_job.get_allocations",
        new=AsyncMock(return_value=dict(DEFAULT_ALLOCATIONS)),
    ), patch(
        "scope_allocation_job.get_backlog", new=AsyncMock(return_value=backlog)
    ), patch(
        "scope_allocation_job.get_focus", new=AsyncMock(return_value=None)
    ), patch(
        "scope_allocation_job.put_item", new_callable=AsyncMock
    ) as put_item, patch(
        "scope_profiles.set_allocations", new_callable=AsyncMock
    ) as set_allocations, patch(
        "scope_allocation_apply.set_allocations", new_callable=AsyncMock
    ) as apply_allocations:
        response = client.post(INTERNAL_PATHS[3], headers=headers)

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "proposed"
    put_item.assert_awaited_once()
    assert put_item.await_args.args == (PROPOSALS_APP, result["proposal_id"])
    assert put_item.await_args.kwargs["status"] == "pending"
    assert put_item.await_args.kwargs["proposed"] == result["proposed"]
    set_allocations.assert_not_awaited()
    apply_allocations.assert_not_awaited()
