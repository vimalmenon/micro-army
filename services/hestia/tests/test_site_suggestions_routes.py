from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from config import settings
from site_review import SiteFetchError, UnsupportedSiteError
from site_suggestions import SuggestionNotFoundError

BASE = "/api/v1/site-suggestions"
HOME = "home.completeautomate.com"
ITEM = {"id": "s1", "site": HOME, "agent": "seo", "status": "new"}


@pytest.fixture
def internal_headers(headers, monkeypatch):
    monkeypatch.setattr(settings, "api_key", headers["X-API-Key"])
    return headers


def test_list_suggestions_passes_filters(client, admin_headers):
    filters = {"site": HOME, "agent": "seo", "status": "new"}
    with patch(
        "src.main.list_site_suggestions", AsyncMock(return_value=[ITEM])
    ) as listing:
        response = client.get(BASE, params=filters, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"items": [ITEM], "total": 1}
    listing.assert_awaited_once_with(**filters)


@pytest.mark.parametrize(
    ("method", "path", "handler", "body"),
    [
        ("GET", BASE, "list_site_suggestions", None),
        ("POST", f"{BASE}/run", "run_site_review", {"site": HOME}),
        ("POST", f"{BASE}/s1/create-story", "create_story_from_suggestion", None),
        ("POST", f"{BASE}/s1/dismiss", "dismiss_suggestion", None),
    ],
)
def test_public_routes_require_admin(
    client, non_admin_headers, method, path, handler, body
):
    with patch(f"src.main.{handler}", AsyncMock()) as action:
        response = client.request(method, path, json=body, headers=non_admin_headers)
    assert response.status_code == 403
    action.assert_not_awaited()


def test_list_suggestions_maps_upstream_error(client, admin_headers):
    with patch(
        "src.main.list_site_suggestions",
        AsyncMock(side_effect=UpstreamError("Clio offline")),
    ):
        response = client.get(BASE, headers=admin_headers)
    assert response.status_code == 502
    assert response.json() == {"detail": "Clio offline"}


def test_run_suggestions(client, admin_headers):
    result = {"site": HOME, "created": 1, "items": [ITEM]}
    with patch("src.main.run_site_review", AsyncMock(return_value=result)) as run:
        response = client.post(
            f"{BASE}/run", json={"site": HOME}, headers=admin_headers
        )
    assert response.status_code == 200
    assert response.json() == result
    run.assert_awaited_once_with(HOME)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (UnsupportedSiteError("unsupported"), 400),
        (SiteFetchError("root offline"), 502),
        (UpstreamError("Clio offline"), 502),
    ],
)
def test_run_returns_only_error_detail(client, admin_headers, error, status):
    with patch("src.main.run_site_review", AsyncMock(side_effect=error)):
        response = client.post(
            f"{BASE}/run", json={"site": HOME}, headers=admin_headers
        )
    assert response.status_code == status
    assert response.json() == {"detail": str(error)}


@pytest.mark.parametrize(
    ("action", "handler", "result"),
    [
        ("create-story", "create_story_from_suggestion", {"identifier": "COM-1"}),
        ("dismiss", "dismiss_suggestion", {**ITEM, "status": "dismissed"}),
    ],
)
def test_suggestion_actions(client, admin_headers, action, handler, result):
    with patch(f"src.main.{handler}", AsyncMock(return_value=result)) as handle:
        response = client.post(f"{BASE}/s1/{action}", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == result
    handle.assert_awaited_once_with("s1")


@pytest.mark.parametrize(
    ("action", "handler"),
    [
        ("create-story", "create_story_from_suggestion"),
        ("dismiss", "dismiss_suggestion"),
    ],
)
@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (SuggestionNotFoundError("missing"), 404, "suggestion not found"),
        (UpstreamError("upstream offline"), 502, "upstream offline"),
    ],
)
def test_suggestion_action_errors(
    client, admin_headers, action, handler, error, status, detail
):
    with patch(f"src.main.{handler}", AsyncMock(side_effect=error)):
        response = client.post(f"{BASE}/missing/{action}", headers=admin_headers)
    assert response.status_code == status
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    ("slug", "site"), [("home", HOME), ("vimalmenon", "vimalmenon.com")]
)
def test_internal_review_requires_key_and_returns_counts(
    client, internal_headers, slug, site
):
    path = f"/api/v1/internal/site-review-{slug}"
    with patch(
        "src.main.run_site_review",
        AsyncMock(return_value={"site": site, "created": 2, "items": [ITEM]}),
    ) as run:
        assert client.post(path).status_code == 401
        run.assert_not_awaited()
        response = client.post(path, headers=internal_headers)
    assert response.status_code == 200
    assert response.json() == {"site": site, "created": 2}
    run.assert_awaited_once_with(site)


@pytest.mark.parametrize(
    "error", [SiteFetchError("offline"), RuntimeError("unexpected")]
)
def test_internal_review_maps_failures_to_bad_gateway(client, internal_headers, error):
    with patch("src.main.run_site_review", AsyncMock(side_effect=error)):
        response = client.post(
            "/api/v1/internal/site-review-home", headers=internal_headers
        )
    assert response.status_code == 502
    assert response.json() == {"detail": str(error)}
