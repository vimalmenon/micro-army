"""Configurable agent hierarchy queries and inheritance (COM-33).

Provides hierarchy traversal functions that use the agent registry instead of
the hardcoded ROLE_HIERARCHY, plus requirement inheritance logic.
"""

from __future__ import annotations

import logging
from typing import Any

from agent_registry import list_agent_records

logger = logging.getLogger(__name__)


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


async def get_hierarchy_tree() -> list[dict[str, Any]]:
    """Build the full hierarchy tree from the registry.

    Returns a list of root nodes (agents with no parent), each containing
    nested children recursively.
    """
    records = await list_agent_records()
    by_id = {record.agent_id: record for record in records}
    children_map: dict[str, list[str]] = {}
    roots: list[str] = []

    for record in records:
        parent = record.parent_id
        if parent is None:
            roots.append(record.agent_id)
        else:
            children_map.setdefault(parent, []).append(record.agent_id)

    def build_node(agent_id: str) -> dict[str, Any]:
        record = by_id[agent_id]
        children = children_map.get(agent_id, [])
        return {
            "agent_id": agent_id,
            "name": record.name,
            "role": record.role,
            "responsibilities": record.responsibilities,
            "parent_id": record.parent_id,
            "children": [build_node(child_id) for child_id in sorted(children)],
        }

    return [build_node(root_id) for root_id in sorted(roots)]


async def get_agent_children(agent_id: str) -> list[dict[str, Any]]:
    """Return direct children of an agent from the registry."""
    records = await list_agent_records()
    children = [record for record in records if record.parent_id == agent_id]
    return [record.model_dump() for record in sorted(children, key=lambda r: r.agent_id)]


async def get_agent_ancestors(agent_id: str) -> list[dict[str, Any]]:
    """Return the ancestor chain (parent, grandparent, etc.) for an agent."""
    records = await list_agent_records()
    by_id = {record.agent_id: record for record in records}
    ancestors: list[dict[str, Any]] = []
    current = agent_id
    seen: set[str] = {agent_id}

    while True:
        record = by_id.get(current)
        if record is None or record.parent_id is None:
            break
        parent_id = record.parent_id
        if parent_id in seen:
            logger.warning("hierarchy cycle detected at %s", parent_id)
            break
        seen.add(parent_id)
        parent = by_id.get(parent_id)
        if parent is None:
            break
        ancestors.append(parent.model_dump())
        current = parent_id

    return ancestors


async def get_agent_descendants(agent_id: str) -> list[dict[str, Any]]:
    """Return all descendants (children, grandchildren, etc.) for an agent."""
    records = await list_agent_records()
    by_id = {record.agent_id: record for record in records}
    children_map: dict[str, list[str]] = {}
    for record in records:
        if record.parent_id:
            children_map.setdefault(record.parent_id, []).append(record.agent_id)

    descendants: list[dict[str, Any]] = []
    queue = [agent_id]
    seen: set[str] = {agent_id}

    while queue:
        current = queue.pop(0)
        children = children_map.get(current, [])
        for child_id in children:
            if child_id in seen:
                logger.warning("hierarchy cycle detected at %s", child_id)
                continue
            seen.add(child_id)
            child = by_id.get(child_id)
            if child:
                descendants.append(child.model_dump())
                queue.append(child_id)

    return sorted(descendants, key=lambda r: r["agent_id"])


async def get_inherited_requirements(
    agent_id: str, *, include_own: bool = True
) -> list[dict[str, Any]]:
    """Return requirements inherited from ancestors.

    Walks up the ancestor chain and collects responsibilities from each parent.
    If include_own is True, the agent's own responsibilities are included first.
    """
    records = await list_agent_records()
    by_id = {record.agent_id: record for record in records}
    agent = by_id.get(agent_id)
    if agent is None:
        return []

    inherited: list[dict[str, Any]] = []
    if include_own:
        for responsibility in agent.responsibilities:
            inherited.append(
                {
                    "agent_id": agent_id,
                    "responsibility": responsibility,
                    "source": "own",
                }
            )

    current = agent_id
    seen: set[str] = set()
    depth = 0

    while True:
        record = by_id.get(current)
        if record is None or record.parent_id is None:
            break
        parent_id = record.parent_id
        if parent_id in seen:
            logger.warning("hierarchy cycle detected at %s", parent_id)
            break
        seen.add(parent_id)
        parent = by_id.get(parent_id)
        if parent is None:
            break
        depth += 1
        for responsibility in parent.responsibilities:
            inherited.append(
                {
                    "agent_id": parent_id,
                    "responsibility": responsibility,
                    "source": "inherited",
                    "inherited_from": parent_id,
                    "depth": depth,
                }
            )
        current = parent_id

    return inherited


async def get_hierarchy_summary() -> dict[str, Any]:
    """Return a summary of the hierarchy structure.

    Includes root count, max depth, and agent counts at each level.
    """
    records = await list_agent_records()
    by_id = {record.agent_id: record for record in records}
    children_map: dict[str, list[str]] = {}
    roots: list[str] = []

    for record in records:
        parent = record.parent_id
        if parent is None:
            roots.append(record.agent_id)
        else:
            children_map.setdefault(parent, []).append(record.agent_id)

    max_depth = 0
    level_counts: dict[int, int] = {}

    def measure_depth(agent_id: str, depth: int) -> None:
        nonlocal max_depth
        max_depth = max(max_depth, depth)
        level_counts[depth] = level_counts.get(depth, 0) + 1
        for child_id in children_map.get(agent_id, []):
            measure_depth(child_id, depth + 1)

    for root_id in roots:
        measure_depth(root_id, 0)

    return {
        "total_agents": len(records),
        "root_count": len(roots),
        "roots": sorted(roots),
        "max_depth": max_depth,
        "level_counts": level_counts,
        "agents_with_children": len(children_map),
        "leaf_agents": len([r for r in records if r.agent_id not in children_map]),
    }
