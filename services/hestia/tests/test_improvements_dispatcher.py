"""Tests for the Postgres-only improvements storage layer (COM-36)."""

import logging
import pytest
from unittest.mock import patch, MagicMock, AsyncMock

from improvement_models import (
    Improvement,
    ImprovementCreate,
    ImprovementUpdate,
    Priority,
    Scope,
    Status,
)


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


@pytest.mark.asyncio
async def test_create_improvement_uses_postgres(improvement_create_data):
    """create_improvement must always route through the Postgres backend."""
    mock_pg_result = MagicMock(spec=Improvement)
    mock_pg_result.title = improvement_create_data.title

    with patch("improvements_pg.create_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.return_value = mock_pg_result

        from improvements import create_improvement
        result = await create_improvement(improvement_create_data)

        mock_pg.assert_awaited_once_with(improvement_create_data)
        assert result is mock_pg_result


@pytest.mark.asyncio
async def test_get_improvement_uses_postgres():
    """get_improvement must route through the Postgres backend."""
    mock_result = MagicMock(spec=Improvement)

    with patch("improvements_pg.get_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.return_value = mock_result

        from improvements import get_improvement
        result = await get_improvement("test-id")

        mock_pg.assert_awaited_once_with("test-id")
        assert result is mock_result


@pytest.mark.asyncio
async def test_list_improvements_uses_postgres():
    """list_improvements must route through the Postgres backend with filters."""
    with patch("improvements_pg.list_improvements", new_callable=AsyncMock) as mock_pg:
        mock_pg.return_value = ([], 0)

        from improvements import list_improvements
        items, total = await list_improvements(
            status=[Status.PROPOSED],
            proposer="code-analyst",
            priority=[Priority.HIGH],
            category="testing",
            scope=Scope.ADMIN,
            sort="priority",
            order="asc",
            limit=5,
            offset=10,
        )

        mock_pg.assert_awaited_once_with(
            status=[Status.PROPOSED],
            proposer="code-analyst",
            priority=[Priority.HIGH],
            category="testing",
            scope=Scope.ADMIN,
            sort="priority",
            order="asc",
            limit=5,
            offset=10,
        )
        assert items == []
        assert total == 0


@pytest.mark.asyncio
async def test_update_improvement_uses_postgres():
    """update_improvement must route through the Postgres backend."""
    mock_result = MagicMock(spec=Improvement)
    mock_result.status = Status.APPROVED
    update = ImprovementUpdate(status=Status.APPROVED)

    with patch("improvements_pg.update_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.return_value = mock_result

        from improvements import update_improvement
        result = await update_improvement("test-id", update)

        mock_pg.assert_awaited_once_with("test-id", update)
        assert result is mock_result


@pytest.mark.asyncio
async def test_delete_improvement_uses_postgres():
    """delete_improvement must route through the Postgres backend."""
    with patch("improvements_pg.delete_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.return_value = True

        from improvements import delete_improvement
        result = await delete_improvement("test-id")

        mock_pg.assert_awaited_once_with("test-id")
        assert result is True


@pytest.mark.asyncio
async def test_update_improvements_batch_uses_postgres():
    """batch updates delegate to the Postgres-backed update path."""
    first = MagicMock(spec=Improvement)
    second = MagicMock(spec=Improvement)

    with patch("improvements_pg.update_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.side_effect = [first, second]

        from improvements import update_improvements_batch
        result = await update_improvements_batch(
            ["id-1", "id-2"],
            Status.CONVERTED,
            story_id="story-1",
            epic_id="epic-1",
        )

        assert mock_pg.await_count == 2
        first_call = mock_pg.await_args_list[0][0]
        assert first_call[0] == "id-1"
        assert first_call[1] == ImprovementUpdate(
            status=Status.CONVERTED, story_id="story-1", epic_id="epic-1"
        )
        assert result == [first, second]


@pytest.mark.asyncio
async def test_create_improvement_logs_and_reraises(improvement_create_data, caplog):
    """Database errors are logged before being re-raised."""
    with patch("improvements_pg.create_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.side_effect = RuntimeError("db down")

        from improvements import create_improvement
        with caplog.at_level(logging.ERROR, logger="improvements"):
            with pytest.raises(RuntimeError, match="db down"):
                await create_improvement(improvement_create_data)

        assert "Failed to create improvement" in caplog.text


@pytest.mark.asyncio
async def test_get_improvement_logs_and_reraises(caplog):
    """get errors are logged before being re-raised."""
    with patch("improvements_pg.get_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.side_effect = RuntimeError("db down")

        from improvements import get_improvement
        with caplog.at_level(logging.ERROR, logger="improvements"):
            with pytest.raises(RuntimeError, match="db down"):
                await get_improvement("test-id")

        assert "Failed to get improvement test-id" in caplog.text


@pytest.mark.asyncio
async def test_list_improvements_logs_and_reraises(caplog):
    """list errors are logged before being re-raised."""
    with patch("improvements_pg.list_improvements", new_callable=AsyncMock) as mock_pg:
        mock_pg.side_effect = RuntimeError("db down")

        from improvements import list_improvements
        with caplog.at_level(logging.ERROR, logger="improvements"):
            with pytest.raises(RuntimeError, match="db down"):
                await list_improvements()

        assert "Failed to list improvements" in caplog.text


@pytest.mark.asyncio
async def test_update_improvement_logs_and_reraises(caplog):
    """update errors are logged before being re-raised."""
    with patch("improvements_pg.update_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.side_effect = RuntimeError("db down")

        from improvements import update_improvement
        with caplog.at_level(logging.ERROR, logger="improvements"):
            with pytest.raises(RuntimeError, match="db down"):
                await update_improvement("test-id", ImprovementUpdate(status=Status.APPROVED))

        assert "Failed to update improvement test-id" in caplog.text


@pytest.mark.asyncio
async def test_delete_improvement_logs_and_reraises(caplog):
    """delete errors are logged before being re-raised."""
    with patch("improvements_pg.delete_improvement", new_callable=AsyncMock) as mock_pg:
        mock_pg.side_effect = RuntimeError("db down")

        from improvements import delete_improvement
        with caplog.at_level(logging.ERROR, logger="improvements"):
            with pytest.raises(RuntimeError, match="db down"):
                await delete_improvement("test-id")

        assert "Failed to delete improvement test-id" in caplog.text
