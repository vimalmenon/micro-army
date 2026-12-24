"""Tests for governance audit log (COM-1003)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

import governance_audit


@pytest.fixture
def mock_clio():
    """Mock Clio KV operations."""
    with patch("main.put_item", new_callable=AsyncMock) as mock_put, \
         patch("main.query_items", new_callable=AsyncMock) as mock_query:
        mock_put.return_value = None
        mock_query.return_value = []
        yield {"put": mock_put, "query": mock_query}


def test_build_audit_entry():
    """Test audit entry structure."""
    entry = governance_audit.build_audit_entry(
        story_id="COM-123",
        field="priority",
        old_value="2",
        new_value="1",
        actor="alice@example.com",
        source="api",
    )
    assert entry["story_id"] == "COM-123"
    assert entry["field"] == "priority"
    assert entry["old_value"] == "2"
    assert entry["new_value"] == "1"
    assert entry["actor"] == "alice@example.com"
    assert entry["source"] == "api"
    assert entry["app"] == "governance-audit"
    assert entry["id"].startswith("COM-123#priority#")
    assert "created_at" in entry


def test_build_audit_entry_with_timestamp():
    """Test audit entry with explicit timestamp."""
    ts = "2026-12-24T10:00:00+00:00"
    entry = governance_audit.build_audit_entry(
        story_id="COM-456",
        field="state",
        old_value="Backlog",
        new_value="In Progress",
        actor="bob@example.com",
        source="ui",
        created_at=ts,
    )
    assert entry["created_at"] == ts
    assert entry["id"] == f"COM-456#state#{ts}"


def test_write_audit_entry_success(mock_clio):
    """Test successful audit write."""
    result = governance_audit.write_audit_entry(
        story_id="COM-123",
        field="priority",
        old_value="2",
        new_value="1",
        actor="alice@example.com",
        source="api",
    )
    assert result is True
    mock_clio["put"].assert_called_once()
    call_args = mock_clio["put"].call_args
    assert call_args[0][0] == "governance-audit"
    assert "COM-123#priority#" in call_args[0][1]


def test_write_audit_entry_fail_soft(mock_clio):
    """Test fail-soft behavior when audit write fails."""
    mock_clio["put"].side_effect = Exception("KV unavailable")
    result = governance_audit.write_audit_entry(
        story_id="COM-123",
        field="priority",
        old_value="2",
        new_value="1",
        actor="alice@example.com",
        source="api",
    )
    assert result is False
    # Should not raise


def test_list_audit_entries_empty(mock_clio):
    """Test listing when no entries exist."""
    result = asyncio.run(governance_audit.list_audit_entries(story_id="COM-123"))
    assert result == []


def test_list_audit_entries_with_data(mock_clio):
    """Test listing with audit entries."""
    mock_clio["query"].return_value = [
        {
            "app": "governance-audit",
            "id": "COM-123#priority#2026-12-24T10:00:00",
            "story_id": "COM-123",
            "field": "priority",
            "old_value": "2",
            "new_value": "1",
            "actor": "alice@example.com",
            "source": "api",
            "created_at": "2026-12-24T10:00:00",
        },
        {
            "app": "governance-audit",
            "id": "COM-123#state#2026-12-24T09:00:00",
            "story_id": "COM-123",
            "field": "state",
            "old_value": "Backlog",
            "new_value": "In Progress",
            "actor": "bob@example.com",
            "source": "ui",
            "created_at": "2026-12-24T09:00:00",
        },
    ]
    result = asyncio.run(governance_audit.list_audit_entries(story_id="COM-123"))
    assert len(result) == 2
    # Should be sorted newest-first
    assert result[0]["created_at"] == "2026-12-24T10:00:00"
    assert result[1]["created_at"] == "2026-12-24T09:00:00"


def test_list_audit_entries_filter_by_actor(mock_clio):
    """Test filtering by actor."""
    mock_clio["query"].return_value = [
        {
            "story_id": "COM-123",
            "field": "priority",
            "actor": "alice@example.com",
            "created_at": "2026-12-24T10:00:00",
        },
        {
            "story_id": "COM-123",
            "field": "state",
            "actor": "bob@example.com",
            "created_at": "2026-12-24T09:00:00",
        },
    ]
    result = asyncio.run(
        governance_audit.list_audit_entries(story_id="COM-123", actor="alice@example.com")
    )
    assert len(result) == 1
    assert result[0]["actor"] == "alice@example.com"


def test_list_audit_entries_limit(mock_clio):
    """Test limit parameter."""
    mock_clio["query"].return_value = [
        {"story_id": "COM-123", "field": f"field{i}", "created_at": f"2026-12-24T{10+i}:00:00"}
        for i in range(10)
    ]
    result = asyncio.run(governance_audit.list_audit_entries(story_id="COM-123", limit=5))
    assert len(result) == 5


def test_list_audit_entries_fail_soft(mock_clio):
    """Test fail-soft when query fails."""
    mock_clio["query"].side_effect = Exception("KV unavailable")
    result = asyncio.run(governance_audit.list_audit_entries(story_id="COM-123"))
    assert result == []
