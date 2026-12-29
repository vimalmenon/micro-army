"""Postgres-backed storage for improvement tracking."""

import logging
from datetime import datetime, timezone
from uuid import uuid4

from improvement_models import (
    Improvement,
    ImprovementCreate,
    ImprovementUpdate,
    Priority,
    Scope,
    Status,
)
from pg_store import get_connection

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS improvements (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    acceptance_criteria TEXT NOT NULL,
    priority TEXT NOT NULL,
    category TEXT NOT NULL,
    scope TEXT NOT NULL,
    evidence TEXT NOT NULL,
    proposer TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'proposed',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    story_id TEXT,
    epic_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_improvements_status ON improvements(status);
CREATE INDEX IF NOT EXISTS idx_improvements_proposer ON improvements(proposer);
CREATE INDEX IF NOT EXISTS idx_improvements_category ON improvements(category);
CREATE INDEX IF NOT EXISTS idx_improvements_scope ON improvements(scope);
CREATE INDEX IF NOT EXISTS idx_improvements_priority ON improvements(priority);
CREATE INDEX IF NOT EXISTS idx_improvements_created_at ON improvements(created_at DESC);
"""


def _now() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def init_schema() -> None:
    """Initialize the improvements table schema."""
    try:
        with get_connection() as conn:
            conn.execute(SCHEMA)
    except Exception:
        logger.exception("Failed to initialize improvements schema")
        raise


async def create_improvement(data: ImprovementCreate) -> Improvement:
    """Create a new improvement and store it in Postgres.
    
    Args:
        data: Improvement creation data
        
    Returns:
        The created improvement with generated ID and timestamps
    """
    now = _now()
    improvement_id = str(uuid4())
    
    improvement = Improvement(
        id=improvement_id,
        title=data.title.strip(),
        description=data.description.strip(),
        acceptance_criteria=data.acceptance_criteria.strip(),
        priority=data.priority,
        category=data.category.strip(),
        scope=data.scope,
        evidence=data.evidence.strip(),
        proposer=data.proposer.strip(),
        status=Status.PROPOSED,
        created_at=now,
        updated_at=now,
    )
    
    try:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO improvements (
                    id, title, description, acceptance_criteria, priority, category,
                    scope, evidence, proposer, status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    improvement.id,
                    improvement.title,
                    improvement.description,
                    improvement.acceptance_criteria,
                    improvement.priority.value,
                    improvement.category,
                    improvement.scope.value,
                    improvement.evidence,
                    improvement.proposer,
                    improvement.status.value,
                    improvement.created_at,
                    improvement.updated_at,
                ),
            )
    except Exception:
        logger.exception("Failed to insert improvement %s", improvement_id)
        raise

    return improvement


async def get_improvement(improvement_id: str) -> Improvement | None:
    """Retrieve an improvement by ID.
    
    Args:
        improvement_id: The improvement ID
        
    Returns:
        The improvement if found, None otherwise
    """
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM improvements WHERE id = %s",
                (improvement_id,),
            ).fetchone()
    except Exception:
        logger.exception("Failed to fetch improvement %s", improvement_id)
        raise
    
    if row is None:
        return None
    
    return _row_to_improvement(row)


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
    """List improvements with optional filters.
    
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
    conditions = []
    params = []
    
    if status:
        placeholders = ", ".join(["%s"] * len(status))
        conditions.append(f"status IN ({placeholders})")
        params.extend([s.value for s in status])
    
    if proposer:
        conditions.append("proposer = %s")
        params.append(proposer)
    
    if priority:
        placeholders = ", ".join(["%s"] * len(priority))
        conditions.append(f"priority IN ({placeholders})")
        params.extend([p.value for p in priority])
    
    if category:
        conditions.append("category = %s")
        params.append(category)
    
    if scope:
        conditions.append("scope = %s")
        params.append(scope.value)
    
    where_clause = " AND ".join(conditions) if conditions else "1=1"
    
    # Validate sort field
    valid_sort_fields = {"created_at", "priority", "status"}
    if sort not in valid_sort_fields:
        sort = "created_at"
    
    # Validate order
    order = "DESC" if order.lower() == "desc" else "ASC"
    
    try:
        with get_connection() as conn:
            # Get total count
            count_row = conn.execute(
                f"SELECT COUNT(*) FROM improvements WHERE {where_clause}",
                params,
            ).fetchone()
            total = count_row[0] if count_row else 0

            # Get paginated results
            rows = conn.execute(
                f"""
                SELECT * FROM improvements
                WHERE {where_clause}
                ORDER BY {sort} {order}
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            ).fetchall()
    except Exception:
        logger.exception("Failed to list improvements")
        raise
    
    improvements = [_row_to_improvement(row) for row in rows]
    return improvements, total


async def update_improvement(
    improvement_id: str, update: ImprovementUpdate
) -> Improvement | None:
    """Update an improvement.
    
    Args:
        improvement_id: The improvement ID
        update: Fields to update
        
    Returns:
        The updated improvement, or None if not found
    """
    existing = await get_improvement(improvement_id)
    if existing is None:
        return None
    
    now = _now()
    updates = []
    params = []
    
    if update.status is not None:
        updates.append("status = %s")
        params.append(update.status.value)
    
    if update.story_id is not None:
        updates.append("story_id = %s")
        params.append(update.story_id)
    
    if update.epic_id is not None:
        updates.append("epic_id = %s")
        params.append(update.epic_id)
    
    if not updates:
        return existing
    
    updates.append("updated_at = %s")
    params.append(now)
    params.append(improvement_id)
    
    try:
        with get_connection() as conn:
            conn.execute(
                f"UPDATE improvements SET {', '.join(updates)} WHERE id = %s",
                params,
            )
    except Exception:
        logger.exception("Failed to update improvement %s", improvement_id)
        raise
    
    updated = await get_improvement(improvement_id)
    return updated


async def delete_improvement(improvement_id: str) -> bool:
    """Delete an improvement.
    
    Args:
        improvement_id: The improvement ID
        
    Returns:
        True if deleted, False if not found
    """
    try:
        with get_connection() as conn:
            result = conn.execute(
                "DELETE FROM improvements WHERE id = %s",
                (improvement_id,),
            )
            return result.rowcount > 0
    except Exception:
        logger.exception("Failed to delete improvement %s", improvement_id)
        raise


def _row_to_improvement(row) -> Improvement:
    """Convert a database row to an Improvement object."""
    return Improvement(
        id=row[0],
        title=row[1],
        description=row[2],
        acceptance_criteria=row[3],
        priority=Priority(row[4]),
        category=row[5],
        scope=Scope(row[6]),
        evidence=row[7],
        proposer=row[8],
        status=Status(row[9]),
        created_at=row[10],
        updated_at=row[11],
        story_id=row[12] if len(row) > 12 else None,
        epic_id=row[13] if len(row) > 13 else None,
    )
