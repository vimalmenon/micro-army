from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


def run_result(**overrides):
    return {
        "reviewed": 1,
        "created": 1,
        "updated": 0,
        "skipped": 0,
        "failed": 0,
        "results": [
            {
                "screenshot_id": "s1",
                "action": "created",
                "review_id": "r1",
                "version": 1,
                "suggestion_count": 1,
                "error": "",
            }
        ],
        "errors": [],
        **overrides,
    }


def test_admin_designer_route(client, admin_headers):
    with patch(
        "sophia_routes.run_designer_review", new=AsyncMock(return_value=run_result())
    ) as run:
        response = client.post(
            "/designer/review",
            json={"limit": 2, "force": True},
            headers=admin_headers,
        )
    assert response.status_code == 200
    assert response.json()["created"] == 1
    run.assert_awaited_once_with(limit=2, force=True, screenshot_ids=None)


def test_admin_designer_route_defaults(client, admin_headers):
    with patch(
        "sophia_routes.run_designer_review", new=AsyncMock(return_value=run_result())
    ) as run:
        response = client.post("/designer/review", headers=admin_headers)
    assert response.status_code == 200
    run.assert_awaited_once_with(limit=5, force=False, screenshot_ids=None)


def test_admin_designer_route_requires_admin(client, non_admin_headers):
    assert client.post("/designer/review", headers=non_admin_headers).status_code == 403


def test_admin_designer_route_upstream_error(client, admin_headers):
    with patch(
        "sophia_routes.run_designer_review",
        new=AsyncMock(side_effect=UpstreamError("clio unavailable")),
    ):
        response = client.post("/designer/review", headers=admin_headers)
    assert response.status_code == 502


def test_internal_designer_route(client, headers, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "api_key", "test-api-key")

    with patch(
        "src.main.run_designer_review", new=AsyncMock(return_value=run_result())
    ) as run:
        response = client.post("/api/v1/internal/designer-review", headers=headers)
    assert response.status_code == 200
    run.assert_awaited_once_with(limit=5, force=False, screenshot_ids=None)

    response = client.post("/api/v1/internal/designer-review")
    assert response.status_code == 401

    with patch(
        "src.main.run_designer_review", new=AsyncMock(return_value=run_result())
    ) as run:
        response = client.post(
            "/api/v1/internal/designer-review",
            json={"limit": 1, "screenshot_ids": ["s1"]},
            headers=headers,
        )
    assert response.status_code == 200
    run.assert_awaited_once_with(limit=1, force=False, screenshot_ids=["s1"])


def test_internal_designer_route_error(client, headers, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "api_key", "test-api-key")

    with patch(
        "src.main.run_designer_review",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        response = client.post("/api/v1/internal/designer-review", headers=headers)
    assert response.status_code == 502


def test_design_review_retrieval_contract(client, admin_headers):
    item = {
        "id": "r1",
        "title": "Design review",
        "target": "screenshot:s1",
        "status": "proposed",
        "decision": "Apply 1 UI/UX improvement",
        "rationale": "Use a Card.",
        "author": "UX Designer",
        "version": 1,
        "versions": [],
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    with patch("sophia_routes.list_reviews", new=AsyncMock(return_value=[item])):
        response = client.get("/design-reviews", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["items"][0]["decision"] == item["decision"]

    with patch(
        "sophia_routes.get_history",
        new=AsyncMock(
            return_value=[
                {
                    "version": 1,
                    "decision": item["decision"],
                    "rationale": item["rationale"],
                    "author": "UX Designer",
                    "created_at": item["created_at"],
                }
            ]
        ),
    ):
        response = client.get("/design-reviews/r1/history", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["versions"][0]["rationale"] == item["rationale"]
