"""Tests for Postgres-backed improvements CRUD operations (COM-36)."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

from improvements_pg import (
    create_improvement,
    delete_improvement,
    get_improvement,
    init_schema,
    list_improvements,
    update_improvement,
)
from improvement_models import (
    Improvement,
    ImprovementCreate,
    ImprovementUpdate,
    Priority,
    Scope,
    Status,
)


@pytest.fixture
def mock_conn():
    """Mock database connection."""
    conn = MagicMock()
    conn.execute = MagicMock()
    return conn


@pytest.fixture
def improvement_create_data():
    """Sample improvement creation data."""
    return ImprovementCreate(
        title="Test Improvement",
        description="A test improvement for unit testing",
        acceptance_criteria="Given X, When Y, Then Z",
        priority=Priority.HIGH,
        category="testing",
        scope=Scope.ADMIN,
        evidence="Test evidence with metrics",
        proposer="code-analyst",
    )


def test_init_schema_creates_table(mock_conn):
    """Test that init_schema executes the CREATE TABLE statement."""
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        init_schema()
        
        # Verify CREATE TABLE was executed
        assert mock_conn.execute.called
        call_args = mock_conn.execute.call_args[0][0]
        assert "CREATE TABLE IF NOT EXISTS improvements" in call_args
        assert "CREATE INDEX" in call_args


@pytest.mark.asyncio
async def test_create_improvement_inserts_row(mock_conn, improvement_create_data):
    """Test that create_improvement inserts a row and returns the improvement."""
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        result = await create_improvement(improvement_create_data)
        
        # Verify INSERT was called
        assert mock_conn.execute.called
        call_args = mock_conn.execute.call_args[0][0]
        assert "INSERT INTO improvements" in call_args
        
        # Verify returned improvement has correct fields
        assert result.title == improvement_create_data.title
        assert result.description == improvement_create_data.description
        assert result.priority == Priority.HIGH
        assert result.scope == Scope.ADMIN
        assert result.status == Status.PROPOSED
        assert result.proposer == "code-analyst"
        assert result.id is not None
        assert result.created_at is not None
        assert result.updated_at is not None


@pytest.mark.asyncio
async def test_get_improvement_returns_improvement(mock_conn):
    """Test that get_improvement returns an improvement when found."""
    # Mock row data
    mock_row = (
        "test-id-123",
        "Test Title",
        "Test Description",
        "Test AC",
        "high",
        "testing",
        "admin",
        "Test evidence",
        "code-analyst",
        "proposed",
        "2026-12-26T00:00:00+00:00",
        "2026-12-26T00:00:00+00:00",
        None,
        None,
    )
    mock_conn.execute.return_value.fetchone.return_value = mock_row
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        result = await get_improvement("test-id-123")
        
        assert result is not None
        assert result.id == "test-id-123"
        assert result.title == "Test Title"
        assert result.priority == Priority.HIGH
        assert result.status == Status.PROPOSED


@pytest.mark.asyncio
async def test_get_improvement_returns_none_when_not_found(mock_conn):
    """Test that get_improvement returns None when improvement doesn't exist."""
    mock_conn.execute.return_value.fetchone.return_value = None
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        result = await get_improvement("nonexistent-id")
        
        assert result is None


@pytest.mark.asyncio
async def test_list_improvements_with_filters(mock_conn):
    """Test that list_improvements applies filters correctly."""
    # Mock count and rows
    mock_conn.execute.return_value.fetchone.return_value = (5,)
    mock_conn.execute.return_value.fetchall.return_value = []
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        items, total = await list_improvements(
            status=[Status.PROPOSED],
            proposer="code-analyst",
            priority=[Priority.HIGH],
            category="testing",
            scope=Scope.ADMIN,
            sort="created_at",
            order="desc",
            limit=10,
            offset=0,
        )
        
        # Verify queries were executed
        assert mock_conn.execute.call_count >= 2  # count + select
        
        # Verify WHERE clause includes filters
        first_call = mock_conn.execute.call_args_list[0][0][0]
        assert "status IN" in first_call or "WHERE" in first_call


@pytest.mark.asyncio
async def test_list_improvements_pagination(mock_conn):
    """Test that list_improvements respects pagination parameters."""
    mock_conn.execute.return_value.fetchone.return_value = (100,)
    mock_conn.execute.return_value.fetchall.return_value = []
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        items, total = await list_improvements(limit=20, offset=40)
        
        # Verify LIMIT and OFFSET in query
        select_call = mock_conn.execute.call_args_list[1][0][0]
        assert "LIMIT" in select_call
        assert "OFFSET" in select_call
        
        # Verify parameters include limit and offset
        params = mock_conn.execute.call_args_list[1][0][1]
        assert 20 in params
        assert 40 in params


@pytest.mark.asyncio
async def test_update_improvement_status(mock_conn):
    """Test that update_improvement updates status and updated_at."""
    # Mock existing improvement (first call)
    mock_row_before = (
        "test-id-123",
        "Test Title",
        "Test Description",
        "Test AC",
        "high",
        "testing",
        "admin",
        "Test evidence",
        "code-analyst",
        "proposed",
        "2026-12-26T00:00:00+00:00",
        "2026-12-26T00:00:00+00:00",
        None,
        None,
    )
    # Mock updated improvement (second call after UPDATE)
    mock_row_after = (
        "test-id-123",
        "Test Title",
        "Test Description",
        "Test AC",
        "high",
        "testing",
        "admin",
        "Test evidence",
        "code-analyst",
        "approved",  # Updated status
        "2026-12-26T00:00:00+00:00",
        "2026-12-26T01:00:00+00:00",  # Updated timestamp
        None,
        None,
    )
    mock_conn.execute.return_value.fetchone.side_effect = [mock_row_before, mock_row_after]
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        update = ImprovementUpdate(status=Status.APPROVED)
        result = await update_improvement("test-id-123", update)
        
        # Verify UPDATE was called
        assert mock_conn.execute.called
        update_call = mock_conn.execute.call_args_list[1][0][0]
        assert "UPDATE improvements SET" in update_call
        assert "status = %s" in update_call
        assert "updated_at = %s" in update_call
        
        # Verify returned improvement has updated status
        assert result.status == Status.APPROVED


@pytest.mark.asyncio
async def test_update_improvement_links_story(mock_conn):
    """Test that update_improvement can link to a story."""
    mock_row_before = (
        "test-id-123",
        "Test Title",
        "Test Description",
        "Test AC",
        "high",
        "testing",
        "admin",
        "Test evidence",
        "code-analyst",
        "approved",
        "2026-12-26T00:00:00+00:00",
        "2026-12-26T00:00:00+00:00",
        None,
        None,
    )
    mock_row_after = (
        "test-id-123",
        "Test Title",
        "Test Description",
        "Test AC",
        "high",
        "testing",
        "admin",
        "Test evidence",
        "code-analyst",
        "approved",
        "2026-12-26T00:00:00+00:00",
        "2026-12-26T01:00:00+00:00",
        "story-456",
        "epic-789",
    )
    mock_conn.execute.return_value.fetchone.side_effect = [mock_row_before, mock_row_after]
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        update = ImprovementUpdate(story_id="story-456", epic_id="epic-789")
        result = await update_improvement("test-id-123", update)
        
        # Verify UPDATE includes story_id and epic_id
        update_call = mock_conn.execute.call_args_list[1][0][0]
        assert "story_id = %s" in update_call
        assert "epic_id = %s" in update_call
        
        # Verify returned improvement has linked IDs
        assert result.story_id == "story-456"
        assert result.epic_id == "epic-789"


@pytest.mark.asyncio
async def test_update_improvement_returns_none_when_not_found(mock_conn):
    """Test that update_improvement returns None when improvement doesn't exist."""
    mock_conn.execute.return_value.fetchone.return_value = None
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        update = ImprovementUpdate(status=Status.APPROVED)
        result = await update_improvement("nonexistent-id", update)
        
        assert result is None


@pytest.mark.asyncio
async def test_delete_improvement_returns_true_when_deleted(mock_conn):
    """Test that delete_improvement returns True when row is deleted."""
    mock_result = MagicMock()
    mock_result.rowcount = 1
    mock_conn.execute.return_value = mock_result
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        result = await delete_improvement("test-id-123")
        
        assert result is True
        
        # Verify DELETE was called
        delete_call = mock_conn.execute.call_args[0][0]
        assert "DELETE FROM improvements" in delete_call


@pytest.mark.asyncio
async def test_delete_improvement_returns_false_when_not_found(mock_conn):
    """Test that delete_improvement returns False when improvement doesn't exist."""
    mock_result = MagicMock()
    mock_result.rowcount = 0
    mock_conn.execute.return_value = mock_result
    
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        
        result = await delete_improvement("nonexistent-id")
        
        assert result is False


def test_improvement_model_validation():
    """Test that Improvement model validates timestamps correctly."""
    improvement = Improvement(
        id="test-id",
        title="Test",
        description="Test description",
        acceptance_criteria="Test AC",
        priority=Priority.HIGH,
        category="testing",
        scope=Scope.ADMIN,
        evidence="Test evidence",
        proposer="code-analyst",
        status=Status.PROPOSED,
        created_at="2026-12-26T00:00:00+00:00",
        updated_at="2026-12-26T00:00:00+00:00",
    )
    
    assert improvement.id == "test-id"
    assert improvement.status == Status.PROPOSED


def test_improvement_create_model():
    """Test that ImprovementCreate model has required fields."""
    data = ImprovementCreate(
        title="Test",
        description="Test description",
        acceptance_criteria="Test AC",
        priority=Priority.MEDIUM,
        category="testing",
        scope=Scope.HOME,
        evidence="Test evidence",
        proposer="code-analyst",
    )
    
    assert data.title == "Test"
    assert data.priority == Priority.MEDIUM
    assert data.scope == Scope.HOME


def test_improvement_update_model_optional_fields():
    """Test that ImprovementUpdate model has all optional fields."""
    update = ImprovementUpdate()
    
    assert update.status is None
    assert update.story_id is None
    assert update.epic_id is None
    
    update_with_values = ImprovementUpdate(
        status=Status.APPROVED,
        story_id="story-123",
        epic_id="epic-456",
    )
    
    assert update_with_values.status == Status.APPROVED
    assert update_with_values.story_id == "story-123"
    assert update_with_values.epic_id == "epic-456"


@pytest.mark.asyncio
async def test_list_improvements_invalid_sort_field_fallback(mock_conn):
    """Test that invalid sort field falls back to created_at."""
    mock_conn.execute.return_value.fetchone.return_value = (0,)
    mock_conn.execute.return_value.fetchall.return_value = []

    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        items, total = await list_improvements(sort="invalid_field")

        assert total == 0
        calls = mock_conn.execute.call_args_list
        assert len(calls) >= 2
        query = calls[1][0][0]
        assert "ORDER BY created_at" in query


@pytest.mark.asyncio
async def test_update_improvement_no_updates_returns_existing(mock_conn):
    """Test that update with no fields returns existing improvement."""
    mock_row = (
        "test-id",
        "Test",
        "Desc",
        "AC",
        "high",
        "cat",
        "admin",
        "ev",
        "oracle",
        "proposed",
        "2026-01-01T00:00:00+00:00",
        "2026-01-01T00:00:00+00:00",
        None,
        None,
    )
    mock_conn.execute.return_value.fetchone.return_value = mock_row

    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        result = await update_improvement("test-id", ImprovementUpdate())

        assert result is not None
        assert result.id == "test-id"


def test_init_schema_handles_connection_error():
    """Test that init_schema logs and re-raises connection errors."""
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.side_effect = RuntimeError("connection failed")
        with pytest.raises(RuntimeError, match="connection failed"):
            init_schema()


@pytest.mark.asyncio
async def test_create_improvement_handles_database_error():
    """Test that create_improvement logs and re-raises insert errors."""
    data = ImprovementCreate(
        title="Test",
        description="Desc",
        acceptance_criteria="AC",
        priority=Priority.HIGH,
        category="cat",
        scope=Scope.ADMIN,
        evidence="ev",
        proposer="oracle",
    )
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.side_effect = RuntimeError("insert failed")
        with pytest.raises(RuntimeError, match="insert failed"):
            await create_improvement(data)


@pytest.mark.asyncio
async def test_get_improvement_handles_database_error():
    """Test that get_improvement logs and re-raises query errors."""
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.side_effect = RuntimeError("query failed")
        with pytest.raises(RuntimeError, match="query failed"):
            await get_improvement("test-id")


@pytest.mark.asyncio
async def test_list_improvements_handles_database_error():
    """Test that list_improvements logs and re-raises query errors."""
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.side_effect = RuntimeError("list failed")
        with pytest.raises(RuntimeError, match="list failed"):
            await list_improvements()


@pytest.mark.asyncio
async def test_update_improvement_handles_database_error():
    """Test that update_improvement logs and re-raises update errors."""
    existing = Improvement(
        id="test-id",
        title="Test",
        description="Desc",
        acceptance_criteria="AC",
        priority=Priority.HIGH,
        category="cat",
        scope=Scope.ADMIN,
        evidence="ev",
        proposer="oracle",
        status=Status.PROPOSED,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    with patch(
        "improvements_pg.get_improvement", new=AsyncMock(return_value=existing)
    ):
        with patch("improvements_pg.get_connection") as mock_get_conn:
            mock_get_conn.side_effect = RuntimeError("update failed")
            with pytest.raises(RuntimeError, match="update failed"):
                await update_improvement(
                    "test-id", ImprovementUpdate(status=Status.APPROVED)
                )


@pytest.mark.asyncio
async def test_delete_improvement_handles_database_error():
    """Test that delete_improvement logs and re-raises delete errors."""
    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.side_effect = RuntimeError("delete failed")
        with pytest.raises(RuntimeError, match="delete failed"):
            await delete_improvement("test-id")


@pytest.mark.asyncio
async def test_list_improvements_sorts_by_created_at_desc_default(mock_conn):
    """Test default sort is created_at descending."""
    mock_conn.execute.return_value.fetchone.return_value = (0,)
    mock_conn.execute.return_value.fetchall.return_value = []

    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        await list_improvements()

        query = mock_conn.execute.call_args_list[1][0][0]
        assert "ORDER BY created_at DESC" in query


@pytest.mark.asyncio
async def test_list_improvements_sorts_ascending(mock_conn):
    """Test list_improvements supports ascending order."""
    mock_conn.execute.return_value.fetchone.return_value = (0,)
    mock_conn.execute.return_value.fetchall.return_value = []

    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        await list_improvements(order="asc")

        query = mock_conn.execute.call_args_list[1][0][0]
        assert "ORDER BY created_at ASC" in query


@pytest.mark.asyncio
async def test_list_improvements_sorts_by_priority_and_status(mock_conn):
    """Test list_improvements supports sorting by priority and status."""
    mock_conn.execute.return_value.fetchone.return_value = (0,)
    mock_conn.execute.return_value.fetchall.return_value = []

    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        await list_improvements(sort="priority", order="asc")
        priority_query = mock_conn.execute.call_args_list[1][0][0]
        assert "ORDER BY priority ASC" in priority_query

        await list_improvements(sort="status", order="desc")
        status_query = mock_conn.execute.call_args_list[3][0][0]
        assert "ORDER BY status DESC" in status_query


@pytest.mark.asyncio
async def test_list_improvements_invalid_order_falls_back_to_asc(mock_conn):
    """Test non-desc order values fall back to ASC."""
    mock_conn.execute.return_value.fetchone.return_value = (0,)
    mock_conn.execute.return_value.fetchall.return_value = []

    with patch("improvements_pg.get_connection") as mock_get_conn:
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        await list_improvements(order="nonsense")

        query = mock_conn.execute.call_args_list[1][0][0]
        assert "ORDER BY created_at ASC" in query
