"""PostgreSQL-backed storage for agent registry (COM-42).

Replaces the Clio KV store with a proper PostgreSQL table structure for
agent registry data. Provides a single source of truth for agent hierarchy,
responsibilities, and configuration.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from agent_objectives import AGENT_ALIASES, ROLE_CATALOG, ROLE_HIERARCHY, ROLE_RESPONSIBILITIES
from agent_registry import AgentRegistryRecord, serialize_record
from pg_store import get_connection
from shared.profiles import STORY_PROFILES

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    responsibilities JSONB NOT NULL DEFAULT '[]',
    parent_id TEXT REFERENCES agents(agent_id) ON DELETE SET NULL,
    profile_enabled JSONB NOT NULL DEFAULT '["admin", "completeautomate", "vimalmenon"]',
    objectives JSONB NOT NULL DEFAULT '[]',
    lessons_enabled BOOLEAN NOT NULL DEFAULT true,
    inherits_objectives BOOLEAN NOT NULL DEFAULT true,
    deleted BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_agents_parent_id ON agents(parent_id);
CREATE INDEX IF NOT EXISTS idx_agents_deleted ON agents(deleted);
"""


def _now() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _canonical_agent_id(agent_id: str) -> str:
    key = _strip(agent_id).lower()
    return AGENT_ALIASES.get(key, key)


def init_schema() -> None:
    """Initialize the agents table schema."""
    with get_connection() as conn:
        conn.execute(SCHEMA)


def _seed_objectives(agent_id: str, responsibilities: list[str]) -> list[dict[str, Any]]:
    """Build default objectives from responsibilities."""
    return [
        {
            "text": responsibility,
            "metric": None,
            "source": "role_default",
            "responsibility": responsibility,
            "profile": "",
        }
        for responsibility in responsibilities
    ]


def default_record(agent_id: str) -> AgentRegistryRecord | None:
    """Build the backward-compatible default registry record from ROLE_CATALOG."""
    key = _canonical_agent_id(agent_id)
    entry = ROLE_CATALOG.get(key)
    if entry is None:
        return None
    responsibilities = list(
        ROLE_RESPONSIBILITIES.get(key) or entry.get("responsibilities") or ()
    )
    # Profile-aware defaults
    if key in ("seo", "content-strategist", "marketing"):
        profile_enabled = ["completeautomate", "vimalmenon"]
    elif key in ("blog-writer", "youtube-script"):
        profile_enabled = ["vimalmenon"]
    else:
        profile_enabled = list(STORY_PROFILES)
    return AgentRegistryRecord(
        agent_id=key,
        name=entry["name"],
        role=entry["role"],
        responsibilities=responsibilities,
        parent_id=ROLE_HIERARCHY.get(key),
        profile_enabled=profile_enabled,
        objectives=_seed_objectives(key, responsibilities),
        lessons_enabled=True,
        inherits_objectives=True,
    )


def default_registry() -> dict[str, AgentRegistryRecord]:
    """Return all default records derived from the legacy role catalog."""
    return {
        agent_id: record
        for agent_id in ROLE_CATALOG
        if (record := default_record(agent_id)) is not None
    }


def _row_to_record(row: tuple) -> AgentRegistryRecord | None:
    """Convert a database row to an AgentRegistryRecord."""
    try:
        return AgentRegistryRecord(
            agent_id=row[0],
            name=row[1],
            role=row[2],
            responsibilities=row[3] if isinstance(row[3], list) else json.loads(row[3]),
            parent_id=row[4],
            profile_enabled=row[5] if isinstance(row[5], list) else json.loads(row[5]),
            objectives=row[6] if isinstance(row[6], list) else json.loads(row[6]),
            lessons_enabled=row[7],
            inherits_objectives=row[8],
        )
    except Exception as exc:
        logger.warning("failed to convert row to record: %s", exc)
        return None


async def create_agent(record: AgentRegistryRecord) -> AgentRegistryRecord:
    """Create a new agent record in PostgreSQL."""
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO agents (
                agent_id, name, role, responsibilities, parent_id,
                profile_enabled, objectives, lessons_enabled, inherits_objectives,
                created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                record.agent_id,
                record.name,
                record.role,
                json.dumps(record.responsibilities),
                record.parent_id,
                json.dumps(record.profile_enabled),
                json.dumps(record.objectives),
                record.lessons_enabled,
                record.inherits_objectives,
                _now(),
                _now(),
            ),
        )
    return record


async def get_agent(agent_id: str) -> AgentRegistryRecord | None:
    """Retrieve an agent by ID."""
    key = _canonical_agent_id(agent_id)
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT agent_id, name, role, responsibilities, parent_id,
                   profile_enabled, objectives, lessons_enabled, inherits_objectives
            FROM agents
            WHERE agent_id = %s AND deleted = false
            """,
            (key,),
        ).fetchone()

    if row is None:
        return None

    return _row_to_record(row)


async def list_agents(
    *, profile: str | None = None, include_deleted: bool = False
) -> list[AgentRegistryRecord]:
    """List all agents, optionally filtered by profile."""
    with get_connection() as conn:
        if include_deleted:
            rows = conn.execute(
                """
                SELECT agent_id, name, role, responsibilities, parent_id,
                       profile_enabled, objectives, lessons_enabled, inherits_objectives
                FROM agents
                ORDER BY agent_id
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT agent_id, name, role, responsibilities, parent_id,
                       profile_enabled, objectives, lessons_enabled, inherits_objectives
                FROM agents
                WHERE deleted = false
                ORDER BY agent_id
                """
            ).fetchall()

    records = [_row_to_record(row) for row in rows]
    records = [r for r in records if r is not None]

    if profile:
        key = _strip(profile).lower()
        records = [r for r in records if key in r.profile_enabled]

    return records


async def update_agent(record: AgentRegistryRecord) -> AgentRegistryRecord:
    """Update an existing agent record."""
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE agents
            SET name = %s,
                role = %s,
                responsibilities = %s,
                parent_id = %s,
                profile_enabled = %s,
                objectives = %s,
                lessons_enabled = %s,
                inherits_objectives = %s,
                updated_at = %s
            WHERE agent_id = %s
            """,
            (
                record.name,
                record.role,
                json.dumps(record.responsibilities),
                record.parent_id,
                json.dumps(record.profile_enabled),
                json.dumps(record.objectives),
                record.lessons_enabled,
                record.inherits_objectives,
                _now(),
                record.agent_id,
            ),
        )
    return record


async def delete_agent(agent_id: str) -> bool:
    """Soft-delete an agent record."""
    key = _canonical_agent_id(agent_id)
    with get_connection() as conn:
        # Reparent children to the deleted agent's parent
        parent_row = conn.execute(
            "SELECT parent_id FROM agents WHERE agent_id = %s",
            (key,),
        ).fetchone()

        if parent_row is None:
            return False

        parent_id = parent_row[0]
        conn.execute(
            "UPDATE agents SET parent_id = %s WHERE parent_id = %s AND deleted = false",
            (parent_id, key),
        )

        # Soft delete the agent
        conn.execute(
            """
            UPDATE agents
            SET deleted = true, updated_at = %s
            WHERE agent_id = %s
            """,
            (_now(), key),
        )

    return True


async def seed_default_agents(
    *, overwrite: bool = False
) -> dict[str, Any]:
    """Seed default agent records into PostgreSQL."""
    defaults = default_registry()
    seeded: list[str] = []
    skipped: list[str] = []

    for agent_id in sorted(defaults):
        record = defaults[agent_id]
        existing = await get_agent(agent_id)

        if existing is not None and not overwrite:
            skipped.append(agent_id)
            continue

        try:
            if existing is None:
                await create_agent(record)
            else:
                await update_agent(record)
            seeded.append(agent_id)
        except Exception as exc:
            logger.warning("failed to seed agent %s: %s", agent_id, exc)
            skipped.append(agent_id)

    return {
        "seeded": seeded,
        "skipped": skipped,
        "total_defaults": len(defaults),
    }
