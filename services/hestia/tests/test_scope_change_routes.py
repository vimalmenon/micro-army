from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from scope_change_duplicates import (
    DuplicateFlagConflictError,
    DuplicateFlagNotFoundError,
)
from scope_change_stories import ScopeChangeNotApprovedError


def test_list_scope_change_requests_filters_overdue(client, admin_headers, monkeypatch):
    monkeypatch.setenv("SCOPE_CHANGE_SLA_SUBMITTED_HOURS", "24")
    path = "/api/v1/oracle/scope/change-requests"
    query_items = AsyncMock(
        return_value=[
            {
                "id": "late",
                "status": "Submitted",
                "submitted_at": "2026-01-01T00:00:00Z",
            },
            {
                "id": "recent",
                "status": "Submitted",
                "submitted_at": "2026-01-02T00:00:00Z",
            },
            {"id": "draft", "status": "Draft", "created_at": "2026-01-01T00:00:00Z"},
        ]
    )
    with patch("scope_change_request.query_items", new=query_items), patch(
        "scope_change_request.datetime"
    ) as clock:
        clock.now.return_value = datetime(2026, 1, 2, 1, tzinfo=timezone.utc)
        all_requests = client.get(path, headers=admin_headers)
        overdue = client.get(path, params={"overdue": "true"}, headers=admin_headers)
        on_track = client.get(
            path,
            params={"status": "Submitted", "overdue": "false"},
            headers=admin_headers,
        )

    assert (
        all_requests.status_code == overdue.status_code == on_track.status_code == 200
    )
    assert [item["id"] for item in all_requests.json()["items"]] == [
        "late",
        "recent",
        "draft",
    ]
    [late] = overdue.json()["items"]
    assert late["id"] == "late"
    assert late["overdue"] is late["escalation_flag"] is True
    assert late["sla_status"] == "overdue"
    assert late["sla_due_at"] == "2026-01-02T00:00:00+00:00"
    assert late["seconds_overdue"] == 3600
    assert [item["id"] for item in on_track.json()["items"]] == ["recent"]


def _result(status="Submitted"):
    return {
        "request": {"id": "scr-1", "status": status},
        "decision": {"id": "scr-1-d", "request_id": "scr-1", "decision": status},
        "applied": True,
        "error": None,
    }


def test_transition_routes(client, admin_headers):
    transition = AsyncMock(return_value=_result())
    with patch("src.main.transition_change_request", new=transition):
        response = client.post(
            "/api/v1/oracle/scope/change-requests/scr-1/transition",
            headers=admin_headers,
            json={"to_status": "Submitted", "rationale": "ready"},
        )
    assert response.status_code == 200
    assert response.json()["request"]["status"] == "Submitted"
    transition.assert_awaited_once_with(
        "scr-1", "Submitted", reviewer=None, rationale="ready"
    )

    with patch(
        "src.main.transition_change_request",
        new=AsyncMock(return_value=_result("Under Review")),
    ):
        response = client.post(
            "/api/v1/scope-changes/scr-1/transition",
            headers=admin_headers,
            json={"status": "Under Review", "reviewer": "alice"},
        )
    assert response.status_code == 200


def test_submitted_request_can_be_approved(client, admin_headers):
    with patch(
        "src.main.transition_change_request",
        new=AsyncMock(return_value=_result("Approved")),
    ) as transition:
        response = client.post(
            "/api/v1/oracle/scope/change-requests/scr-1/transition",
            headers=admin_headers,
            json={"to_status": "Approved", "rationale": "Looks good"},
        )
    assert response.status_code == 200
    assert response.json()["request"]["status"] == "Approved"
    transition.assert_awaited_once_with(
        "scr-1", "Approved", reviewer=None, rationale="Looks good"
    )


def test_transition_errors(client, admin_headers):
    from scope_change_lifecycle import ReviewerRequiredError, TransitionConflictError

    with patch(
        "src.main.transition_change_request",
        new=AsyncMock(
            side_effect=TransitionConflictError(
                "Approved", "Under Review", ["Withdrawn"]
            )
        ),
    ):
        response = client.post(
            "/api/v1/oracle/scope/change-requests/scr-1/transition",
            headers=admin_headers,
            json={"to_status": "Under Review"},
        )
    assert response.status_code == 409
    assert response.json()["detail"]["allowed_transitions"] == ["Withdrawn"]

    with patch(
        "src.main.transition_change_request",
        new=AsyncMock(side_effect=ReviewerRequiredError("Approved")),
    ):
        response = client.post(
            "/api/v1/oracle/scope/change-requests/scr-1/transition",
            headers=admin_headers,
            json={"to_status": "Approved"},
        )
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "reviewer_required"
    assert "Assign a reviewer" in response.json()["detail"]["message"]


def test_decisions_routes(client, admin_headers):
    request = AsyncMock(return_value={"id": "scr-1", "status": "Submitted"})
    records = AsyncMock(
        return_value=[
            {
                "id": "scr-1-d",
                "request_id": "scr-1",
                "reviewer": "alice",
                "timestamp": "now",
                "decision": "Submitted",
            }
        ]
    )
    with patch("src.main.get_change_request", new=request), patch(
        "src.main.list_decision_records", new=records
    ):
        response = client.get(
            "/api/v1/oracle/scope/change-requests/scr-1/decisions",
            headers=admin_headers,
        )
        alias = client.get(
            "/api/v1/scope-changes/scr-1/decisions", headers=admin_headers
        )
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == "scr-1-d"
    assert alias.status_code == 200

    with patch("src.main.get_change_request", new=AsyncMock(return_value=None)):
        response = client.get(
            "/api/v1/oracle/scope/change-requests/scr-1/decisions",
            headers=admin_headers,
        )
    assert response.status_code == 404


def test_transition_upstream_errors(client, admin_headers):
    with patch(
        "src.main.transition_change_request",
        new=AsyncMock(side_effect=UpstreamError("change request not found")),
    ):
        response = client.post(
            "/api/v1/oracle/scope/change-requests/scr-1/transition",
            headers=admin_headers,
            json={"to_status": "Submitted"},
        )
    assert response.status_code == 404

    with patch(
        "src.main.transition_change_request",
        new=AsyncMock(side_effect=UpstreamError("clio unavailable")),
    ):
        response = client.post(
            "/api/v1/oracle/scope/change-requests/scr-1/transition",
            headers=admin_headers,
            json={"to_status": "Submitted"},
        )
    assert response.status_code == 502


def test_transition_and_decisions_require_admin(client, non_admin_headers):
    transition = client.post(
        "/api/v1/oracle/scope/change-requests/scr-1/transition",
        headers=non_admin_headers,
        json={"to_status": "Submitted"},
    )
    decisions = client.get(
        "/api/v1/oracle/scope/change-requests/scr-1/decisions",
        headers=non_admin_headers,
    )
    assert transition.status_code == 403
    assert decisions.status_code == 403


_REQUEST_PATH = "/api/v1/oracle/scope/change-requests/scr-1"
_STORIES_PATH = f"{_REQUEST_PATH}/stories"
_STORIES_ALIAS = "/api/v1/scope-changes/scr-1/stories"


@pytest.mark.parametrize("path", [_STORIES_PATH, _STORIES_ALIAS])
def test_story_conversion_routes(client, admin_headers, path):
    story = {"title": "Add X", "description": "...", "priority": 2}
    link = {
        "identifier": "COM-101",
        "title": "Add X",
        "url": "https://x/COM-101",
        "priority": 2,
        "created_at": "2026-12-22T00:00:00+00:00",
    }
    request = {"id": "scr-1", "status": "Approved", "linked_stories": [link]}
    convert = AsyncMock(return_value={"request": request, "created": [link]})
    with patch("src.main.create_stories_for_change_request", new=convert):
        response = client.post(path, headers=admin_headers, json={"stories": [story]})
    assert response.status_code == 200
    assert response.json()["request"]["id"] == "scr-1"
    assert response.json()["request"]["linked_stories"] == [link]
    assert response.json()["created"] == [link]
    convert.assert_awaited_once_with(
        "scr-1", [{**story, "acceptance_criteria": "", "parent": None}]
    )


@pytest.mark.parametrize("links", [None, [{"identifier": "COM-101"}]])
def test_scope_change_detail_returns_linked_stories(client, admin_headers, links):
    request = {"id": "scr-1", "status": "Approved"}
    if links is not None:
        request["linked_stories"] = links
    with patch("src.main.get_change_request", new=AsyncMock(return_value=request)):
        response = client.get(_REQUEST_PATH, headers=admin_headers)
    assert response.status_code == 200
    assert [link["identifier"] for link in response.json()["linked_stories"]] == [
        link["identifier"] for link in (links or [])
    ]


@pytest.mark.parametrize("path", [_STORIES_PATH, _STORIES_ALIAS])
def test_story_conversion_requires_admin(client, non_admin_headers, path):
    convert = AsyncMock()
    with patch("src.main.create_stories_for_change_request", new=convert):
        response = client.post(
            path, headers=non_admin_headers, json={"stories": [{"title": "Add X"}]}
        )
    assert response.status_code == 403
    convert.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ScopeChangeNotApprovedError("must be Approved"), 400),
        (ValueError("invalid story"), 400),
        (UpstreamError("change request not found"), 404),
        (UpstreamError("clio down"), 502),
        (RuntimeError("unexpected failure"), 502),
    ],
)
def test_story_conversion_errors(client, admin_headers, error, status):
    with patch(
        "src.main.create_stories_for_change_request", new=AsyncMock(side_effect=error)
    ):
        response = client.post(
            _STORIES_PATH, headers=admin_headers, json={"stories": [{"title": "Add X"}]}
        )
    assert response.status_code == status
    assert response.json()["detail"] == str(error)


@pytest.mark.parametrize(
    "stories",
    [[], [{"title": ""}], [{"title": " "}], [{"title": "Add X", "priority": 5}]],
)
def test_story_conversion_validates_body(client, admin_headers, stories):
    convert = AsyncMock()
    with patch("src.main.create_stories_for_change_request", new=convert):
        response = client.post(
            _STORIES_PATH, headers=admin_headers, json={"stories": stories}
        )
    assert response.status_code == 422
    convert.assert_not_awaited()


def test_create_change_request_returns_intake_detection(client, admin_headers):
    created = {
        "id": "scr-new",
        "status": "Draft",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "base_version": 1,
        "proposed_scope_text": "scope",
        "proposed_in_scope": ["alpha"],
        "proposed_out_of_scope": ["z"],
        "diff": {
            "in_scope_added": [],
            "in_scope_removed": [],
            "out_of_scope_added": [],
        },
        "duplicate_candidates": [
            {
                "request_id": "scr-open",
                "status": "Submitted",
                "similarity": 1.0,
                "reasons": ["identical_scope_lists"],
                "shared_in_scope": ["alpha"],
                "shared_out_of_scope": ["z"],
            }
        ],
        "conflicts": [
            {
                "kind": "active_story_conflict",
                "message": "Changing scope for 'beta' conflicts with 1 active story: COM-1.",
                "feature": "beta",
                "story_ids": ["COM-1"],
            }
        ],
    }
    create = AsyncMock(return_value=created)
    with patch("src.main.create_change_request", new=create):
        response = client.post(
            "/api/v1/oracle/scope/change-requests",
            headers=admin_headers,
            json={
                "proposed_scope_text": "scope",
                "in_scope": ["alpha"],
                "out_of_scope": ["z"],
                "note": "please review",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["duplicate_candidates"][0]["request_id"] == "scr-open"
    assert body["conflicts"][0]["story_ids"] == ["COM-1"]
    create.assert_awaited_once_with(
        "scope", ["alpha"], ["z"], "admin", "please review", None
    )


_DUPLICATE_FLAG_PATHS = [
    "/api/v1/oracle/scope/change-requests/scr-new/duplicate-flags/scr-old",
    "/api/v1/scope-changes/scr-new/duplicate-flags/scr-old",
]


@pytest.mark.parametrize("path", _DUPLICATE_FLAG_PATHS)
@pytest.mark.parametrize("decision", ["dismiss", "merge"])
def test_duplicate_flag_resolution_routes(client, admin_headers, path, decision):
    path = f"{path}/{decision}"
    merged = decision == "merge"
    resolution = {
        "candidate_request_id": "scr-old",
        "decision": "merged" if merged else "dismissed",
        "audit_event_id": "dup-1",
        "merged_into": "scr-old" if merged else None,
    }
    resolve = AsyncMock(
        return_value={
            "request": {
                "id": "scr-new",
                "status": "Withdrawn" if merged else "Draft",
                "duplicate_resolutions": [resolution],
                "merged_into": resolution["merged_into"],
            },
            "resolution": resolution,
            "audit_event_id": "dup-1",
            "candidate_request": (
                {"id": "scr-old", "status": "Submitted"} if merged else None
            ),
        }
    )
    with patch("src.main.resolve_duplicate_flag", new=resolve):
        response = client.post(
            path, headers=admin_headers, json={"actor": "vimal", "reason": "reviewed"}
        )
        assert response.status_code == 200, response.text
        resolve.assert_awaited_once_with(
            "scr-new", "scr-old", decision, actor="vimal", reason="reviewed"
        )
        body = response.json()
        assert body["audit_event_id"] == "dup-1"
        assert body["resolution"] == body["request"]["duplicate_resolutions"][0]
        assert all(
            body["resolution"][key] == value for key, value in resolution.items()
        )
        assert body["request"]["merged_into"] == resolution["merged_into"]
        if merged:
            assert body["candidate_request"]["id"] == "scr-old"
        else:
            assert body["candidate_request"] is None

        resolve.reset_mock()
        response = client.post(path, headers=admin_headers)
        assert response.status_code == 200
        resolve.assert_awaited_once_with(
            "scr-new", "scr-old", decision, actor="admin", reason=""
        )


@pytest.mark.parametrize("path", _DUPLICATE_FLAG_PATHS)
@pytest.mark.parametrize("decision", ["dismiss", "merge"])
def test_duplicate_flag_resolution_requires_admin(
    client, non_admin_headers, path, decision
):
    resolve = AsyncMock()
    with patch("src.main.resolve_duplicate_flag", new=resolve):
        response = client.post(f"{path}/{decision}", headers=non_admin_headers)
    assert response.status_code == 403
    resolve.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (DuplicateFlagNotFoundError("flag not found"), 404),
        (DuplicateFlagConflictError("flag already resolved"), 409),
        (ValueError("cannot merge into itself"), 400),
        (UpstreamError("change request not found"), 404),
        (UpstreamError("audit unavailable"), 502),
        (RuntimeError("unexpected failure"), 502),
    ],
)
def test_duplicate_flag_route_errors(client, admin_headers, error, status):
    with patch("src.main.resolve_duplicate_flag", new=AsyncMock(side_effect=error)):
        response = client.post(
            f"{_DUPLICATE_FLAG_PATHS[0]}/merge", headers=admin_headers
        )
    assert response.status_code == status
    assert response.json()["detail"] == str(error)


def test_scope_audit_route_returns_duplicate_resolution_fields(client, admin_headers):
    event = {
        "id": "dup-1",
        "event_type": "duplicate_flag_resolution",
        "request_id": "scr-new",
        "candidate_request_id": "scr-old",
        "decision": "merged",
        "action": "merged",
        "merged_into": "scr-old",
    }
    audit = AsyncMock(return_value=[event])
    with patch("src.main.list_audit_events", new=audit):
        response = client.get(
            "/api/v1/oracle/scope/audit?limit=10", headers=admin_headers
        )

    audit.assert_awaited_once_with(10)
    assert response.status_code == 200
    [item] = response.json()["items"]
    assert {key: item[key] for key in event} == event
