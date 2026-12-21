from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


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

    assert all_requests.status_code == overdue.status_code == on_track.status_code == 200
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
