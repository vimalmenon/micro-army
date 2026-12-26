"""Configurable objective inheritance across the agent hierarchy (COM-34).

Agents inherit objectives from their parent chain unless they override them
(profile or role override) or have ``inherits_objectives`` disabled in the
agent registry. Oracle is the root; directives set on Oracle flow down to the
Product Owner and from there to Code Analyst, Quality Analyst, SEO, UX Designer
and any other inheriting descendants.
"""

from __future__ import annotations

import logging
from typing import Any

from agent_objectives import (
    ROLE_HIERARCHY,
    SOURCE_OVERRIDE,
    get_effective_objectives,
    resolve_agent,
    resolve_profile,
)
from agent_registry import get_agent_record, list_agent_records, save_agent_record

logger = logging.getLogger(__name__)


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


async def _registry_by_id() -> dict[str, Any]:
    try:
        records = await list_agent_records()
    except Exception as exc:  # noqa: BLE001 — inheritance fails soft to legacy defaults
        logger.warning("could not load agent registry for inheritance: %s", exc)
        records = []
    return {record.agent_id: record for record in records}


async def get_objectives_with_inheritance(
    agent_id: str, profile: str | None = None
) -> dict[str, Any]:
    """Return own, inherited and effective objectives for one agent.

    - ``own_objectives``: this agent's own effective objectives (override or
      derived/profile-intent).
    - ``inherited_objectives``: objectives inherited from ancestor agents,
      annotated with ``inherited_from``, ``depth`` and inheritance metadata.
    - ``objectives`` / ``items``: effective objectives. When the agent has its
      own override they replace inherited objectives; otherwise own objectives
      are extended with inherited ones.
    - ``inherits_objectives``: whether inheritance is enabled for the agent.
    """
    canonical, _ = resolve_agent(agent_id)
    profile_name, _ = await resolve_profile(profile)
    own = await get_effective_objectives(canonical, profile_name)
    own_objectives = [dict(item) for item in own.get("objectives", [])]
    overridden = own.get("source") == SOURCE_OVERRIDE

    records = await _registry_by_id()
    record = records.get(canonical)
    if record is None:
        record = await get_agent_record(canonical)
    inherits = bool(getattr(record, "inherits_objectives", True))
    parent_id = getattr(record, "parent_id", None) if record is not None else None
    if parent_id is None:
        parent_id = ROLE_HIERARCHY.get(canonical)

    inherited_objectives: list[dict[str, Any]] = []
    chain: list[str] = []
    if inherits:
        visited: set[str] = {canonical}
        current = parent_id
        depth = 1
        while current and current not in visited:
            visited.add(current)
            try:
                parent_effective = await get_effective_objectives(current, profile_name)
            except Exception as exc:  # noqa: BLE001 — fail soft per ancestor
                logger.warning(
                    "could not load parent objectives for %s (from %s): %s",
                    canonical,
                    current,
                    exc,
                )
                break
            parent_source = parent_effective.get("source", "")
            parent_overridden = parent_source == SOURCE_OVERRIDE
            for objective in parent_effective.get("objectives", []):
                item = dict(objective)
                item.update(
                    {
                        "inherited_from": current,
                        "depth": depth,
                        "inheritance_source": parent_source,
                        "parent_override": parent_overridden,
                    }
                )
                inherited_objectives.append(item)
            chain.append(current)

            parent_record = records.get(current)
            if parent_record is None:
                parent_record = await get_agent_record(current)
            if parent_record is not None and not getattr(
                parent_record, "inherits_objectives", True
            ):
                break
            next_parent = (
                getattr(parent_record, "parent_id", None)
                if parent_record is not None
                else None
            )
            current = next_parent or ROLE_HIERARCHY.get(current)
            depth += 1

    if overridden or not inherits:
        effective = list(own_objectives)
    else:
        effective = [*own_objectives, *[dict(item) for item in inherited_objectives]]

    result = {
        **own,
        "agent_id": _strip(agent_id).lower(),
        "inherits_objectives": inherits,
        "parent_id": parent_id,
        "overridden": overridden,
        "override_source": own.get("source") if overridden else None,
        "own_objectives": own_objectives,
        "inherited_objectives": inherited_objectives,
        "inherited_count": len(inherited_objectives),
        "inheritance_chain": chain,
        "objectives": effective,
        "items": effective,
    }
    return result


async def set_objective_inheritance(agent_id: str, inherits: bool) -> dict[str, Any]:
    """Enable or disable objective inheritance for one agent in the registry."""
    canonical, _ = resolve_agent(agent_id)
    if not isinstance(inherits, bool):
        raise ValueError("inherits_objectives must be a boolean")
    record = await get_agent_record(canonical)
    if record is None:
        raise ValueError(f"unknown agent '{canonical}'")
    updated = record.model_copy(update={"inherits_objectives": inherits})
    saved = await save_agent_record(updated)
    return {
        "agent_id": saved.agent_id,
        "inherits_objectives": saved.inherits_objectives,
        "record": saved.model_dump(),
    }
