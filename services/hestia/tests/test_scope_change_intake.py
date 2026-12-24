"""Tests for scope change intake (COM-966)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

import scope_change_intake


@pytest.fixture
def mock_clio():
    """Mock Clio KV operations."""
    with patch("scope_change_intake.put_item", new_callable=AsyncMock) as mock_put, \
         patch("scope_change_intake.get_item", new_callable=AsyncMock) as mock_get, \
         patch("scope_change_intake.query_items", new_callable=AsyncMock) as mock_query:
        mock_put.return_value = None
        mock_get.return_value = None
        mock_query.return_value = []
        yield {
            "put": mock_put,
            "get": mock_get,
            "query": mock_query,
        }


@pytest.fixture
def mock_profiles():
    """Mock scope profile lookups."""
    with patch("scope_change_intake.get_profile", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = {"name": "admin", "allocations": {}}
        yield mock_get


@pytest.fixture
def mock_audit():
    """Mock profile audit recording."""
    with patch("scope_change_intake.record_profile_change", new_callable=AsyncMock) as mock_record:
        mock_record.return_value = {"id": "audit-123"}
        yield mock_record


def test_create_valid_intake_request(mock_clio, mock_profiles, mock_audit):
    """Valid submission creates a pending request and records audit."""
    result = asyncio.run(
        scope_change_intake.create_scope_change_intake(
            requester="alice@example.com",
            profile_id="admin",
            change_type="add",
            focus_areas=["feature-x"],
            rationale="Need this for Q1 goals",
            acceptance_criteria="Feature X ships and is documented",
            submitted_by="alice@example.com",
            correlation_id="corr-123",
            is_admin=False,
        )
    )
    assert result["id"].startswith("scr-intake-")
    assert result["status"] == "pending_approval"
    assert result["requester"] == "alice@example.com"
    assert result["profile_id"] == "admin"
    assert result["change_type"] == "add"
    assert result["focus_areas"] == ["feature-x"]
    assert result["rationale"] == "Need this for Q1 goals"
    assert result["acceptance_criteria"] == "Feature X ships and is documented"
    assert result["submitted_by"] == "alice@example.com"
    assert result["correlation_id"] == "corr-123"
    assert result["is_admin_submission"] is False
    assert "created_at" in result
    assert "updated_at" in result
    mock_clio["put"].assert_called_once()
    mock_audit.assert_called_once()


def test_create_missing_requester(mock_clio, mock_profiles, mock_audit):
    """Missing requester raises ValueError and persists nothing."""
    with pytest.raises(ValueError, match="requester is required"):
        asyncio.run(
            scope_change_intake.create_scope_change_intake(
                requester="",
                profile_id="admin",
                change_type="add",
                rationale="Need this",
                acceptance_criteria="It works",
            )
        )
    mock_clio["put"].assert_not_called()
    mock_audit.assert_not_called()


def test_create_missing_rationale(mock_clio, mock_profiles, mock_audit):
    """Missing rationale raises ValueError and persists nothing."""
    with pytest.raises(ValueError, match="rationale is required"):
        asyncio.run(
            scope_change_intake.create_scope_change_intake(
                requester="alice@example.com",
                profile_id="admin",
                change_type="add",
                rationale="",
                acceptance_criteria="It works",
            )
        )
    mock_clio["put"].assert_not_called()


def test_create_missing_acceptance_criteria(mock_clio, mock_profiles, mock_audit):
    """Missing acceptance_criteria raises ValueError and persists nothing."""
    with pytest.raises(ValueError, match="acceptance_criteria is required"):
        asyncio.run(
            scope_change_intake.create_scope_change_intake(
                requester="alice@example.com",
                profile_id="admin",
                change_type="add",
                rationale="Need this",
                acceptance_criteria="",
            )
        )
    mock_clio["put"].assert_not_called()


def test_create_invalid_change_type(mock_clio, mock_profiles, mock_audit):
    """Invalid change_type raises ValueError and persists nothing."""
    with pytest.raises(ValueError, match="change_type must be"):
        asyncio.run(
            scope_change_intake.create_scope_change_intake(
                requester="alice@example.com",
                profile_id="admin",
                change_type="invalid",
                rationale="Need this",
                acceptance_criteria="It works",
            )
        )
    mock_clio["put"].assert_not_called()


def test_create_invalid_profile(mock_clio, mock_profiles, mock_audit):
    """Unknown profile raises ValueError and persists nothing."""
    mock_profiles.return_value = None
    with pytest.raises(ValueError, match="Unknown scope profile"):
        asyncio.run(
            scope_change_intake.create_scope_change_intake(
                requester="alice@example.com",
                profile_id="nonexistent",
                change_type="add",
                rationale="Need this",
                acceptance_criteria="It works",
            )
        )
    mock_clio["put"].assert_not_called()


def test_create_non_admin_always_pending(mock_clio, mock_profiles, mock_audit):
    """Non-admin submission is always pending_approval regardless of is_admin flag."""
    result = asyncio.run(
        scope_change_intake.create_scope_change_intake(
            requester="bob@example.com",
            profile_id="admin",
            change_type="modify",
            rationale="Change needed",
            acceptance_criteria="Updated",
            is_admin=False,
        )
    )
    assert result["status"] == "pending_approval"
    assert result["is_admin_submission"] is False


def test_list_intake_requests(mock_clio):
    """List returns items with total count."""
    mock_clio["query"].return_value = [
        {
            "app": "scope-change-intake",
            "id": "scr-intake-1",
            "requester": "alice@example.com",
            "profile_id": "admin",
            "change_type": "add",
            "status": "pending_approval",
            "created_at": "2026-12-23T10:00:00+00:00",
        },
        {
            "app": "scope-change-intake",
            "id": "scr-intake-2",
            "requester": "bob@example.com",
            "profile_id": "vimalmenon",
            "change_type": "modify",
            "status": "approved",
            "created_at": "2026-12-23T11:00:00+00:00",
        },
    ]
    result = asyncio.run(scope_change_intake.list_scope_change_intake_requests())
    assert result["total"] == 2
    assert len(result["items"]) == 2
    assert result["items"][0]["id"] == "scr-intake-2"  # sorted by created_at desc
    assert result["items"][1]["id"] == "scr-intake-1"


def test_list_intake_requests_with_profile_filter(mock_clio):
    """List filters by profile_id."""
    mock_clio["query"].return_value = [
        {
            "app": "scope-change-intake",
            "id": "scr-intake-1",
            "profile_id": "admin",
            "created_at": "2026-12-23T10:00:00+00:00",
        },
        {
            "app": "scope-change-intake",
            "id": "scr-intake-2",
            "profile_id": "vimalmenon",
            "created_at": "2026-12-23T11:00:00+00:00",
        },
    ]
    result = asyncio.run(
        scope_change_intake.list_scope_change_intake_requests(profile_id="admin")
    )
    assert result["total"] == 1
    assert result["items"][0]["profile_id"] == "admin"


def test_list_intake_requests_with_status_filter(mock_clio):
    """List filters by status."""
    mock_clio["query"].return_value = [
        {
            "app": "scope-change-intake",
            "id": "scr-intake-1",
            "status": "pending_approval",
            "created_at": "2026-12-23T10:00:00+00:00",
        },
        {
            "app": "scope-change-intake",
            "id": "scr-intake-2",
            "status": "approved",
            "created_at": "2026-12-23T11:00:00+00:00",
        },
    ]
    result = asyncio.run(
        scope_change_intake.list_scope_change_intake_requests(status="approved")
    )
    assert result["total"] == 1
    assert result["items"][0]["status"] == "approved"


def test_list_intake_requests_with_pagination(mock_clio):
    """List supports limit and offset."""
    mock_clio["query"].return_value = [
        {"app": "scope-change-intake", "id": f"scr-intake-{i}", "created_at": f"2026-12-23T{10+i}:00:00+00:00"}
        for i in range(5)
    ]
    result = asyncio.run(
        scope_change_intake.list_scope_change_intake_requests(limit=2, offset=1)
    )
    assert result["total"] == 5
    assert len(result["items"]) == 2


def test_get_intake_request(mock_clio):
    """Get returns a single request by ID."""
    mock_clio["get"].return_value = {
        "app": "scope-change-intake",
        "id": "scr-intake-123",
        "requester": "alice@example.com",
        "profile_id": "admin",
        "change_type": "add",
        "status": "pending_approval",
    }
    result = asyncio.run(
        scope_change_intake.get_scope_change_intake_request("scr-intake-123")
    )
    assert result["id"] == "scr-intake-123"
    assert result["requester"] == "alice@example.com"


def test_get_intake_request_not_found(mock_clio):
    """Get returns None for unknown ID."""
    mock_clio["get"].return_value = None
    result = asyncio.run(
        scope_change_intake.get_scope_change_intake_request("scr-intake-unknown")
    )
    assert result is None
