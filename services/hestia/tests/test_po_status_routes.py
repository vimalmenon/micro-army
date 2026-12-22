from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from po_status import SuggestionNotFoundError, SuggestionStateError

CAPTURE_PATH = "/po/capture-status"
SUGGESTIONS_PATH = "/po/ux-suggestions"
CREATE_PATH = f"{SUGGESTIONS_PATH}/s1/create-story"
DISMISS_PATH = f"{SUGGESTIONS_PATH}/s1/dismiss"


def test_admin_capture_status(client, admin_headers):
    items = [
        {"source": "alerts", "status": "ok"},
        {"source": "feedback", "status": "failed"},
    ]
    with patch(
        "sophia_routes.list_capture_status", new=AsyncMock(return_value=items)
    ) as listing:
        response = client.get(CAPTURE_PATH, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "last_run": None,
                "last_success": None,
                "items_captured": 0,
                "failures": 0,
                **item,
            }
            for item in items
        ]
    }
    listing.assert_awaited_once_with()


@pytest.mark.parametrize(("query", "limit"), [("?limit=3", 3), ("", 5)])
def test_admin_ux_suggestions(client, admin_headers, query, limit):
    item = {"id": "s1", "title": "Improve the panel", "priority": 2}
    with patch(
        "sophia_routes.list_ux_suggestions", new=AsyncMock(return_value=[item])
    ) as listing:
        response = client.get(SUGGESTIONS_PATH + query, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "description": "",
                "profile": "admin",
                "screen": "",
                "viewport": "",
                "severity": "medium",
                "evidence_screenshot_ids": [],
                "component": "",
                "standard": "",
                "source": "UX Designer",
                "created_at": "",
                "updated_at": "",
                "status": "open",
                "reason": "",
                "created_identifier": None,
                "created_url": None,
                "accepted_by": "",
                "accepted_at": "",
                "dismissed_by": "",
                "dismissed_at": "",
                "verification_status": "",
                "verified": False,
                "verification": {},
                "verification_evidence_capture_ids": [],
                "verification_baseline_capture_id": "",
                "verification_post_capture_id": "",
                "verification_reason": "",
                "verification_story_id": "",
                "verification_updated_at": "",
                **item,
            }
        ]
    }
    listing.assert_awaited_once_with(limit=limit)


@pytest.mark.parametrize(
    ("path", "handler"),
    [(CAPTURE_PATH, "list_capture_status"), (SUGGESTIONS_PATH, "list_ux_suggestions")],
)
def test_admin_listing_upstream_error(client, admin_headers, path, handler):
    with patch(
        f"sophia_routes.{handler}",
        new=AsyncMock(side_effect=UpstreamError("Clio unavailable")),
    ):
        response = client.get(path, headers=admin_headers)
    assert response.status_code == 502
    assert response.json() == {"detail": "Clio unavailable"}


def test_admin_create_story_from_suggestion(client, admin_headers):
    expected = {"identifier": "COM-777", "url": None, "suggestion_id": "s1"}
    with patch(
        "sophia_routes.create_story_from_ux_suggestion",
        new=AsyncMock(return_value=expected),
    ) as create:
        response = client.post(CREATE_PATH, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == expected
    create.assert_awaited_once_with("s1", accepted_by="vimal.webs@gmail.com")


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (SuggestionNotFoundError("UX suggestion not found"), 404),
        (SuggestionStateError("UX suggestion is already dismissed"), 409),
        (ValueError("invalid input"), 400),
        (UpstreamError("Clio unavailable"), 502),
        (RuntimeError("unexpected failure"), 502),
    ],
)
def test_admin_create_story_error(client, admin_headers, error, status):
    with patch(
        "sophia_routes.create_story_from_ux_suggestion",
        new=AsyncMock(side_effect=error),
    ):
        response = client.post(CREATE_PATH, headers=admin_headers)
    assert response.status_code == status
    assert response.json() == {"detail": str(error)}


def test_admin_dismiss_ux_suggestion(client, admin_headers):
    item = {
        "id": "s1",
        "title": "Improve the panel",
        "priority": 2,
        "status": "dismissed",
        "reason": "Not actionable",
        "dismissed_by": "reviewer",
    }
    with patch(
        "sophia_routes.dismiss_ux_suggestion", new=AsyncMock(return_value=item)
    ) as dismiss:
        response = client.post(
            DISMISS_PATH,
            headers=admin_headers,
            json={"reason": "Not actionable", "dismissed_by": "reviewer"},
        )
    assert response.status_code == 200
    assert response.json()["status"] == "dismissed"
    assert response.json()["reason"] == "Not actionable"
    dismiss.assert_awaited_once_with(
        "s1", reason="Not actionable", dismissed_by="reviewer"
    )


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (SuggestionNotFoundError("UX suggestion not found"), 404),
        (SuggestionStateError("UX suggestion is already accepted"), 409),
        (ValueError("dismissal reason is required"), 400),
        (UpstreamError("Clio unavailable"), 502),
    ],
)
def test_admin_dismiss_ux_suggestion_error(client, admin_headers, error, status):
    with patch("sophia_routes.dismiss_ux_suggestion", new=AsyncMock(side_effect=error)):
        response = client.post(DISMISS_PATH, headers=admin_headers)
    assert response.status_code == status
    assert response.json() == {"detail": str(error)}


@pytest.mark.parametrize(
    ("method", "path", "handler"),
    [
        ("GET", CAPTURE_PATH, "list_capture_status"),
        ("GET", SUGGESTIONS_PATH, "list_ux_suggestions"),
        ("POST", CREATE_PATH, "create_story_from_ux_suggestion"),
        ("POST", DISMISS_PATH, "dismiss_ux_suggestion"),
    ],
)
def test_po_status_requires_admin(client, non_admin_headers, method, path, handler):
    with patch(f"sophia_routes.{handler}", new_callable=AsyncMock) as upstream:
        assert (
            client.request(method, path, headers=non_admin_headers).status_code == 403
        )
    upstream.assert_not_awaited()
