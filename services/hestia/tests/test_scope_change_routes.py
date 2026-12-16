from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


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
