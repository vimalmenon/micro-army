"""Postgres-backed storage for improvement tracking.

All improvement persistence goes through Postgres (see ``improvements_pg``).
The previous Clio/DynamoDB fallback has been retired so the API always reads
and writes the same table.
"""

import logging

from improvement_models import (
    Improvement,
    ImprovementCreate,
    ImprovementUpdate,
    Priority,
    Scope,
    Status,
)

logger = logging.getLogger(__name__)


async def create_improvement(data: ImprovementCreate) -> Improvement:
    """Create a new improvement in Postgres.

    Args:
        data: Improvement creation data

    Returns:
        The created improvement with generated ID and timestamps
    """
    try:
        from improvements_pg import create_improvement as pg_create

        return await pg_create(data)
    except Exception:
        logger.exception("Failed to create improvement: title=%s", data.title)
        raise


async def get_improvement(improvement_id: str) -> Improvement | None:
    """Retrieve an improvement by ID from Postgres.

    Args:
        improvement_id: The improvement ID

    Returns:
        The improvement if found, None otherwise
    """
    try:
        from improvements_pg import get_improvement as pg_get

        return await pg_get(improvement_id)
    except Exception:
        logger.exception("Failed to get improvement %s", improvement_id)
        raise


async def list_improvements(
    *,
    status: list[Status] | None = None,
    proposer: str | None = None,
    priority: list[Priority] | None = None,
    category: str | None = None,
    scope: Scope | None = None,
    sort: str = "created_at",
    order: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Improvement], int]:
    """List improvements with optional filters from Postgres.

    Args:
        status: Filter by status (can be multiple)
        proposer: Filter by proposer agent ID
        priority: Filter by priority (can be multiple)
        category: Filter by category
        scope: Filter by scope
        sort: Sort field (created_at, priority, status)
        order: Sort order (asc, desc)
        limit: Page size
        offset: Pagination offset

    Returns:
        Tuple of (list of improvements, total count)
    """
    try:
        from improvements_pg import list_improvements as pg_list

        return await pg_list(
            status=status,
            proposer=proposer,
            priority=priority,
            category=category,
            scope=scope,
            sort=sort,
            order=order,
            limit=limit,
            offset=offset,
        )
    except Exception:
        logger.exception("Failed to list improvements")
        raise


async def update_improvement(
    improvement_id: str, update: ImprovementUpdate
) -> Improvement | None:
    """Update an improvement in Postgres.

    Args:
        improvement_id: The improvement ID
        update: Fields to update

    Returns:
        The updated improvement, or None if not found
    """
    try:
        from improvements_pg import update_improvement as pg_update

        return await pg_update(improvement_id, update)
    except Exception:
        logger.exception("Failed to update improvement %s", improvement_id)
        raise


async def delete_improvement(improvement_id: str) -> bool:
    """Delete an improvement from Postgres.

    Args:
        improvement_id: The improvement ID

    Returns:
        True if deleted, False if not found
    """
    try:
        from improvements_pg import delete_improvement as pg_delete

        return await pg_delete(improvement_id)
    except Exception:
        logger.exception("Failed to delete improvement %s", improvement_id)
        raise


async def update_improvements_batch(
    improvement_ids: list[str],
    status: Status,
    story_id: str | None = None,
    epic_id: str | None = None,
) -> list[Improvement]:
    """Update multiple improvements with the same status and optional links.

    Args:
        improvement_ids: List of improvement IDs to update
        status: New status
        story_id: Optional story ID to link
        epic_id: Optional epic ID to link

    Returns:
        List of updated improvements
    """
    updated = []
    for improvement_id in improvement_ids:
        update = ImprovementUpdate(status=status, story_id=story_id, epic_id=epic_id)
        result = await update_improvement(improvement_id, update)
        if result:
            updated.append(result)

    return updated
