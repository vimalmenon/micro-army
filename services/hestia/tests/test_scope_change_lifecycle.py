import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import scope_change_lifecycle as lifecycle
from athena_client import UpstreamError


def _request(status="Draft", **fields):
    return {
        "id": "scr-1",
        "status": status,
        "requested_by": "requester",
        "reviewer": None,
        **fields,
    }


def test_transition_matrix_and_result():
    assert lifecycle.allowed_transitions("pending") == [
        "Approved",
        "Rejected",
        "Under Review",
        "Withdrawn",
    ]
    assert lifecycle.build_transition_result("pending", "Under Review") == {
        "valid": True,
        "from_status": "Submitted",
        "to_status": "Under Review",
        "allowed_transitions": [
            "Approved",
            "Rejected",
            "Under Review",
            "Withdrawn",
        ],
    }
    for current, targets in {
        "Draft": ["Submitted", "Withdrawn"],
        "Submitted": ["Approved", "Rejected", "Under Review", "Withdrawn"],
        "Under Review": ["Approved", "Rejected", "Withdrawn"],
        "Approved": ["Withdrawn"],
        "Rejected": [],
        "Withdrawn": [],
    }.items():
        assert lifecycle.allowed_transitions(current) == targets

    with pytest.raises(lifecycle.TransitionConflictError) as raised:
        lifecycle.validate_transition("Approved", "Under Review")
    assert raised.value.allowed_transitions == ["Withdrawn"]
    assert "Cannot move Approved → Under Review. Allowed: Withdrawn" in str(
        raised.value
    )


def test_transition_submitted_and_preserves_input():
    request = _request()
    put_item = AsyncMock(return_value={})
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(lifecycle, "put_item", new=put_item):
        result = asyncio.run(lifecycle.transition_change_request("scr-1", "Submitted"))

    assert result["applied"] is True
    assert result["request"]["status"] == "Submitted"
    assert result["decision"]["reviewer"] == "requester"
    assert result["decision"]["decision"] == "Submitted"
    assert result["decision"]["from_status"] == "Draft"
    assert request["status"] == "Draft"
    assert put_item.await_count == 2
    assert put_item.await_args_list[0].args[0] == lifecycle.DECISIONS_APP
    assert put_item.await_args_list[1].args[0] == lifecycle.CHANGE_REQUESTS_APP
    persisted = put_item.await_args_list[1].kwargs
    timestamp = result["decision"]["timestamp"]
    for field in ("status_changed_at", "submitted_at"):
        assert persisted[field] == result["request"][field] == timestamp
    assert result["request"]["sla_status"] == "on_track"
    assert "sla_status" not in persisted


def test_under_review_assigns_reviewer_but_approval_requires_persisted_reviewer():
    request = _request(status="Submitted", submitted_at="2026-01-01T00:00:00Z")
    put_item = AsyncMock(return_value={})
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(lifecycle, "put_item", new=put_item):
        result = asyncio.run(
            lifecycle.transition_change_request(
                "scr-1", "Under Review", reviewer="alice@example.com"
            )
        )
    assert result["request"]["reviewer"] == "alice@example.com"
    persisted = put_item.await_args_list[1].kwargs
    timestamp = result["decision"]["timestamp"]
    for field in ("status_changed_at", "review_started_at"):
        assert persisted[field] == result["request"][field] == timestamp
    assert persisted["submitted_at"] == request["submitted_at"]

    request = _request(status="Under Review")
    put_item = AsyncMock()
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(lifecycle, "put_item", new=put_item):
        with pytest.raises(lifecycle.ReviewerRequiredError, match="Assign a reviewer"):
            asyncio.run(lifecycle.transition_change_request("scr-1", "Approved"))
    put_item.assert_not_awaited()


@pytest.mark.parametrize("target", ["Approved", "Rejected"])
def test_submitted_decision_requires_assigned_reviewer(target):
    request = _request(status="Submitted")
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(lifecycle, "put_item", new=AsyncMock()) as put_item:
        with pytest.raises(lifecycle.ReviewerRequiredError):
            asyncio.run(
                lifecycle.transition_change_request(
                    "scr-1", target, reviewer="body-reviewer", rationale="Looks good"
                )
            )
    put_item.assert_not_awaited()


@pytest.mark.parametrize("target", ["Approved", "Rejected"])
def test_submitted_decision_persists_with_assigned_reviewer(target):
    request = _request(status="Submitted", reviewer="rev@example.com")
    put_item = AsyncMock(return_value={})
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(lifecycle, "put_item", new=put_item):
        result = asyncio.run(
            lifecycle.transition_change_request("scr-1", target, rationale="Looks good")
        )
    assert result["request"]["status"] == target
    assert result["decision"]["reviewer"] == "rev@example.com"
    assert result["decision"]["timestamp"]
    assert result["decision"]["decision"] == target
    assert result["decision"]["rationale"] == "Looks good"
    assert put_item.await_args_list[0].args[0] == lifecycle.DECISIONS_APP
    assert put_item.await_args_list[1].args[0] == lifecycle.CHANGE_REQUESTS_APP


@pytest.mark.parametrize("target", ["Approved", "Rejected", "Withdrawn"])
def test_transitions_with_assigned_reviewer(target):
    current = "Under Review" if target != "Withdrawn" else "Submitted"
    request = _request(status=current, reviewer="rev@example.com")
    put_item = AsyncMock(return_value={})
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(lifecycle, "put_item", new=put_item):
        result = asyncio.run(
            lifecycle.transition_change_request("scr-1", target, rationale="Looks good")
        )
    assert result["request"]["status"] == target
    assert result["request"]["sla_status"] == "closed"
    assert result["request"]["overdue"] is False
    assert result["request"]["escalation_flag"] is False
    assert result["decision"]["reviewer"] == "rev@example.com"
    assert result["decision"]["rationale"] == "Looks good"
    assert put_item.await_args_list[0].args[0] == lifecycle.DECISIONS_APP


def test_write_failures_are_fail_soft(caplog):
    request = _request()
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(
        lifecycle,
        "put_item",
        new=AsyncMock(side_effect=RuntimeError("kv down")),
    ):
        result = asyncio.run(lifecycle.transition_change_request("scr-1", "Submitted"))
    assert result["applied"] is False
    assert result["decision"] is None
    assert result["request"]["status"] == "Draft"
    assert result["request"]["sla_status"] == "not_applicable"
    assert "scope change transition write failed" in caplog.text

    put_item = AsyncMock(side_effect=[None, RuntimeError("kv down")])
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=request)
    ), patch.object(lifecycle, "put_item", new=put_item):
        result = asyncio.run(lifecycle.transition_change_request("scr-1", "Submitted"))
    assert result["applied"] is False
    assert result["request"]["status"] == "Draft"


def test_missing_request_and_decision_listing():
    with patch.object(
        lifecycle, "get_change_request", new=AsyncMock(return_value=None)
    ), pytest.raises(UpstreamError, match="change request not found"):
        asyncio.run(lifecycle.transition_change_request("scr-1", "Submitted"))

    query_items = AsyncMock(
        return_value=[
            {
                "app": "scope-change-decisions",
                "id": "scr-1-b",
                "request_id": "scr-1",
                "timestamp": "2",
            },
            {
                "app": "scope-change-decisions",
                "id": "scr-1-a",
                "request_id": "scr-1",
                "timestamp": "1",
            },
            {
                "app": "scope-change-decisions",
                "id": "scr-1-x",
                "request_id": "scr-2",
                "timestamp": "0",
            },
        ]
    )
    with patch.object(lifecycle, "query_items", new=query_items):
        records = asyncio.run(lifecycle.list_decision_records("scr-1"))
    query_items.assert_awaited_once_with(lifecycle.DECISIONS_APP, id_prefix="scr-1-")
    assert [record["id"] for record in records] == ["scr-1-a", "scr-1-b"]
    assert "app" not in records[0]
