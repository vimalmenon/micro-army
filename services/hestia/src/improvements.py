"""Clio-backed storage for improvement tracking."""

import logging
from datetime import datetime, timezone
from uuid import uuid4

from clio_client import get_item_strict, put_item, query_items
from config import settings
from improvement_models import (
    Improvement,
    ImprovementCreate,
    ImprovementUpdate,
    Priority,
    Scope,
    Status,
)

APP = "improvements"

logger = logging.getLogger(__name__)

# Flag to determine which backend to use
USE_POSTGRES = bool(settings.database_url)


def _now() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


async def create_improvement(data: ImprovementCreate) -> Improvement:
    """Create a new improvement and store it in the configured backend.
    
    Args:
        data: Improvement creation data
        
    Returns:
        The created improvement with generated ID and timestamps
    """
    if USE_POSTGRES:
        from improvements_pg import create_improvement as pg_create
        return await pg_create(data)
    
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
    
    await put_item(
        APP,
        improvement_id,
        **improvement.model_dump(exclude={"id"}),
    )
    
    return improvement


async def get_improvement(improvement_id: str) -> Improvement | None:
    """Retrieve an improvement by ID.
    
    Args:
        improvement_id: The improvement ID
        
    Returns:
        The improvement if found, None otherwise
    """
    if USE_POSTGRES:
        from improvements_pg import get_improvement as pg_get
        return await pg_get(improvement_id)
    
    try:
        item = await get_item_strict(APP, improvement_id)
        if item is None:
            return None
        return Improvement.model_validate({"id": improvement_id, **item})
    except Exception as exc:
        logger.warning("Failed to get improvement %s: %s", improvement_id, exc)
        return None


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
    if USE_POSTGRES:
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
    try:
        items = await query_items(APP, strict=True)
    except Exception as exc:
        logger.error("Failed to query improvements: %s", exc)
        return [], 0
    
    # Convert to Improvement objects
    improvements = []
    for item in items:
        try:
            improvement_id = item.get("id")
            if not improvement_id:
                continue
            improvements.append(Improvement.model_validate({"id": improvement_id, **item}))
        except Exception as exc:
            logger.warning("Failed to validate improvement: %s", exc)
            continue
    
    # Apply filters
    if status:
        improvements = [imp for imp in improvements if imp.status in status]
    
    if proposer:
        improvements = [imp for imp in improvements if imp.proposer == proposer.strip()]
    
    if priority:
        improvements = [imp for imp in improvements if imp.priority in priority]
    
    if category:
        improvements = [imp for imp in improvements if imp.category == category.strip()]
    
    if scope:
        improvements = [imp for imp in improvements if imp.scope == scope]
    
    # Sort
    reverse = order.lower() == "desc"
    
    if sort == "priority":
        # high > medium > low
        priority_order = {Priority.HIGH: 0, Priority.MEDIUM: 1, Priority.LOW: 2}
        improvements.sort(key=lambda x: priority_order[x.priority], reverse=reverse)
    elif sort == "status":
        status_order = {
            Status.PROPOSED: 0,
            Status.APPROVED: 1,
            Status.DELAYED: 2,
            Status.CONVERTED: 3,
            Status.REJECTED: 4,
        }
        improvements.sort(key=lambda x: status_order[x.status], reverse=reverse)
    else:  # created_at
        improvements.sort(key=lambda x: x.created_at, reverse=reverse)
    
    # Paginate
    total = len(improvements)
    improvements = improvements[offset : offset + limit]
    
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
    if USE_POSTGRES:
        from improvements_pg import update_improvement as pg_update
        return await pg_update(improvement_id, update)
    
    existing = await get_improvement(improvement_id)
    if existing is None:
        return None
    
    # Apply updates
    update_data = update.model_dump(exclude_unset=True)
    
    if "status" in update_data:
        existing.status = update_data["status"]
    
    if "story_id" in update_data:
        existing.story_id = update_data["story_id"]
    
    if "epic_id" in update_data:
        existing.epic_id = update_data["epic_id"]
    
    existing.updated_at = _now()
    
    # Save back to Clio
    await put_item(
        APP,
        improvement_id,
        **existing.model_dump(exclude={"id"}),
    )
    
    return existing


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
