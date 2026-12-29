"""Configurable agent registry schema and store (COM-32 / COM-43).

Replaces the hardcoded ``ROLE_CATALOG`` / ``ROLE_HIERARCHY`` as the long-term
source of truth while staying backward compatible during migration:

- Records live in the configured backend (PostgreSQL when ``HESTIA_DATABASE_URL``
  is set, Clio KV otherwise). Legacy fields ``id`` / ``reports_to`` are kept as
  mirrors so existing ``/agents`` consumers continue to read the same records.
- When a record is missing or partial, defaults are derived from the legacy
  ``ROLE_CATALOG`` / ``ROLE_HIERARCHY`` so existing agents keep working until
  the registry is seeded.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from agent_objectives import (
    AGENT_ALIASES,
    ROLE_CATALOG,
    ROLE_HIERARCHY,
    ROLE_RESPONSIBILITIES,
)
from clio_client import get_item, put_item, query_items
from config import settings
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator
from shared.profiles import STORY_PROFILES

# Flag to determine which backend to use
USE_POSTGRES = bool(settings.database_url)

AGENT_REGISTRY_APP = "agents"
REGISTRY_APP = AGENT_REGISTRY_APP
# qa is a Q&A feature, not an agent — keep it in ROLE_CATALOG for backward
# compatibility but exclude it from the registry migration.
MIGRATION_EXCLUDED_AGENT_IDS = frozenset({"quality-assurance"})
MIGRATION_TIMESTAMP_FIELDS = frozenset({"created_at", "updated_at"})

logger = logging.getLogger(__name__)


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _canonical_agent_id(agent_id: str) -> str:
    key = _strip(agent_id).lower()
    return AGENT_ALIASES.get(key, key)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentRegistryRecord(BaseModel):
    """Configurable agent registry record (COM-32 schema)."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    agent_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    role: str = Field(min_length=1)
    responsibilities: list[str] = Field(default_factory=list)
    parent_id: str | None = None
    profile_enabled: list[str] = Field(
        default_factory=lambda: list(STORY_PROFILES)
    )
    objectives: list[dict[str, Any]] = Field(default_factory=list)
    lessons_enabled: bool = True
    inherits_objectives: bool = Field(
        default=True,
        validation_alias=AliasChoices("inherits_objectives", "inherit_objectives"),
    )

    @field_validator("agent_id", "name", "role", mode="before")
    @classmethod
    def _strip_required(cls, value: object) -> str:
        text = _strip(value)
        if not text:
            raise ValueError("must be a non-empty string")
        return text

    @field_validator("agent_id", mode="after")
    @classmethod
    def _canonical_id(cls, value: str) -> str:
        return _canonical_agent_id(value)

    @field_validator("parent_id", mode="before")
    @classmethod
    def _strip_parent(cls, value: object) -> str | None:
        if value is None:
            return None
        text = _strip(value)
        return _canonical_agent_id(text) if text else None

    @field_validator("responsibilities", mode="before")
    @classmethod
    def _clean_responsibilities(cls, value: object) -> list[str]:
        if not isinstance(value, (list, tuple)):
            return []
        return [text for item in value if (text := _strip(item))]

    @field_validator("profile_enabled", mode="before")
    @classmethod
    def _clean_profiles(cls, value: object) -> list[str]:
        if not isinstance(value, (list, tuple)):
            return list(STORY_PROFILES)
        profiles: list[str] = []
        for item in value:
            text = _strip(item)
            if text and text not in profiles:
                profiles.append(text)
        return profiles or list(STORY_PROFILES)

    @field_validator("lessons_enabled", mode="before")
    @classmethod
    def _strict_bool(cls, value: object) -> bool:
        if not isinstance(value, bool):
            raise ValueError("lessons_enabled must be a boolean")
        return value

    @field_validator("inherits_objectives", mode="before")
    @classmethod
    def _strict_inherits(cls, value: object) -> bool:
        if not isinstance(value, bool):
            raise ValueError("inherits_objectives must be a boolean")
        return value

    @field_validator("objectives", mode="before")
    @classmethod
    def _clean_objectives(cls, value: object) -> list[dict[str, Any]]:
        if not isinstance(value, (list, tuple)):
            return []
        cleaned: list[dict[str, Any]] = []
        for item in value:
            if isinstance(item, dict) and _strip(item.get("text")):
                cleaned.append(dict(item))
            elif isinstance(item, str) and _strip(item):
                cleaned.append({"text": _strip(item)})
        return cleaned


def _seed_objectives(agent_id: str, responsibilities: list[str]) -> list[dict[str, Any]]:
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
    # Profile-aware defaults: SEO/Content Strategist/Marketing for completeautomate/vimalmenon only
    # Blog Writer/YouTube Script for vimalmenon only
    # All others for all profiles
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


def migration_agent_ids() -> list[str]:
    """Return the 10 existing agents migrated to the registry (excludes quality-assurance)."""
    return sorted(
        agent_id
        for agent_id in ROLE_CATALOG
        if agent_id not in MIGRATION_EXCLUDED_AGENT_IDS
    )


def migration_records() -> dict[str, AgentRegistryRecord]:
    """Build the default registry records for all migrated legacy agents."""
    defaults = default_registry()
    return {
        agent_id: defaults[agent_id]
        for agent_id in migration_agent_ids()
        if agent_id in defaults
    }


def record_from_document(
    doc: object, fallback_id: str | None = None
) -> AgentRegistryRecord | None:
    """Normalize a stored legacy or new-schema document into a registry record."""
    if not isinstance(doc, dict):
        return None
    raw_id = _strip(doc.get("agent_id")) or _strip(doc.get("id")) or _strip(fallback_id)
    if not raw_id:
        return None
    key = _canonical_agent_id(raw_id)
    base = default_record(key)

    name = _strip(doc.get("name")) or (base.name if base else "")
    role = _strip(doc.get("role")) or (base.role if base else "")
    if not name or not role:
        return None

    if "responsibilities" in doc:
        responsibilities = doc.get("responsibilities")
    elif base is not None:
        responsibilities = base.responsibilities
    else:
        responsibilities = []

    if "parent_id" in doc:
        parent_id = doc.get("parent_id")
    elif _strip(doc.get("reports_to")):
        parent_id = doc.get("reports_to")
    elif base is not None:
        parent_id = base.parent_id
    else:
        parent_id = None

    if "profile_enabled" in doc:
        profile_enabled = doc.get("profile_enabled")
    elif base is not None:
        profile_enabled = base.profile_enabled
    else:
        profile_enabled = list(STORY_PROFILES)

    if "objectives" in doc:
        objectives = doc.get("objectives")
    elif base is not None:
        objectives = base.objectives
    else:
        objectives = []

    lessons_enabled = doc.get("lessons_enabled")
    if not isinstance(lessons_enabled, bool):
        lessons_enabled = base.lessons_enabled if base is not None else True

    raw_inherits = doc.get("inherits_objectives", doc.get("inherit_objectives"))
    if isinstance(raw_inherits, bool):
        inherits_objectives = raw_inherits
    else:
        inherits_objectives = (
            base.inherits_objectives if base is not None else True
        )

    try:
        return AgentRegistryRecord(
            agent_id=key,
            name=name,
            role=role,
            responsibilities=responsibilities,
            parent_id=parent_id,
            profile_enabled=profile_enabled,
            objectives=objectives,
            lessons_enabled=lessons_enabled,
            inherits_objectives=inherits_objectives,
        )
    except Exception as exc:  # noqa: BLE001 — skip malformed stored records
        logger.warning("skipping malformed agent registry record %s: %s", key, exc)
        return None


def serialize_record(record: AgentRegistryRecord) -> dict[str, Any]:
    """Serialize a record, mirroring legacy keys for existing consumers."""
    data = record.model_dump()
    return {
        **data,
        # Compatibility mirrors for /agents and older registry readers.
        "id": record.agent_id,
        "reports_to": record.parent_id,
    }


def validate_registry(records: Iterable[AgentRegistryRecord]) -> None:
    """Validate uniqueness, parent existence and acyclicity of records."""
    by_id = {record.agent_id: record for record in records}
    if not by_id:
        return
    for record in by_id.values():
        parent = record.parent_id
        if parent is None:
            continue
        if parent == record.agent_id:
            raise ValueError(f"agent {record.agent_id} cannot be its own parent")
        if parent not in by_id:
            raise ValueError(
                f"agent {record.agent_id} has unknown parent {parent}"
            )
    for record in by_id.values():
        seen: set[str] = {record.agent_id}
        current = record.parent_id
        while current is not None:
            if current in seen:
                raise ValueError(
                    f"agent hierarchy cycle detected at {current}"
                )
            seen.add(current)
            current = by_id[current].parent_id


async def get_agent_record(
    agent_id: str, *, include_defaults: bool = True
) -> AgentRegistryRecord | None:
    """Read one registry record from the configured backend, falling back to the seed record."""
    key = _canonical_agent_id(agent_id)
    if not key:
        return None
    if USE_POSTGRES:
        try:
            from agents_pg import get_agent as pg_get
            record = await pg_get(key)
        except Exception as exc:  # noqa: BLE001 — registry read fails soft
            logger.warning("agent registry read failed for %s: %s", key, exc)
            record = None
        if record is not None:
            return record
        return default_record(key) if include_defaults else None
    try:
        doc = await get_item(AGENT_REGISTRY_APP, key)
    except Exception as exc:  # noqa: BLE001 — registry read fails soft
        logger.warning("agent registry read failed for %s: %s", key, exc)
        doc = None
    if isinstance(doc, dict) and doc.get("deleted") is True:
        return None
    record = record_from_document(doc, fallback_id=key) if doc else None
    if record is not None:
        return record
    return default_record(key) if include_defaults else None


async def list_agent_records(
    *, include_defaults: bool = True, profile: str | None = None
) -> list[AgentRegistryRecord]:
    """List registry records, merging stored records over legacy defaults.

    When ``profile`` is provided, only records with that profile in
    ``profile_enabled`` are returned.
    """
    if USE_POSTGRES:
        try:
            from agents_pg import list_agents as pg_list
            records = list(await pg_list(include_deleted=False))
        except Exception as exc:  # noqa: BLE001 — registry listing fails soft
            logger.warning("agent registry list failed: %s", exc)
            records = []
        if include_defaults:
            defaults = default_registry()
            stored_ids = {r.agent_id for r in records}
            for agent_id in sorted(defaults):
                if agent_id not in stored_ids:
                    records.append(defaults[agent_id])
            records.sort(key=lambda r: r.agent_id)
        if profile:
            key = _strip(profile).lower()
            records = [r for r in records if key in r.profile_enabled]
        return records
    try:
        items = await query_items(AGENT_REGISTRY_APP)
    except Exception as exc:  # noqa: BLE001 — registry listing fails soft
        logger.warning("agent registry list failed: %s", exc)
        items = []
    stored: dict[str, AgentRegistryRecord] = {}
    deleted_ids: set[str] = set()
    for item in items or []:
        if isinstance(item, dict) and item.get("deleted") is True:
            raw_id = _strip(item.get("agent_id")) or _strip(item.get("id"))
            if raw_id:
                deleted_ids.add(_canonical_agent_id(raw_id))
            continue
        record = record_from_document(item)
        if record is not None:
            stored[record.agent_id] = record
    merged: dict[str, AgentRegistryRecord] = (
        default_registry() if include_defaults else {}
    )
    for deleted_id in deleted_ids:
        merged.pop(deleted_id, None)
    merged.update(stored)
    records = [merged[key] for key in sorted(merged)]
    if profile:
        key = _strip(profile).lower()
        records = [
            record for record in records if key in record.profile_enabled
        ]
    return records


async def delete_agent_record(agent_id: str) -> bool:
    """Soft-delete an agent registry record and detach its direct children.

    Default records are derived from the legacy catalog, so deletion writes a
    tombstone document in the backend; list/get readers ignore tombstoned records
    until the id is saved again.
    """
    if USE_POSTGRES:
        try:
            from agents_pg import delete_agent as pg_delete
            deleted = await pg_delete(agent_id)
            if deleted:
                logger.info("deleted agent registry record %s in Postgres", agent_id)
            return deleted
        except Exception as exc:  # noqa: BLE001
            logger.error("agent registry delete failed for %s: %s", agent_id, exc)
            raise
    key = _canonical_agent_id(agent_id)
    if not key:
        return False
    records = await list_agent_records(include_defaults=True)
    by_id = {record.agent_id: record for record in records}
    record = by_id.get(key)
    if record is None:
        return False
    now = _now()
    await put_item(
        AGENT_REGISTRY_APP,
        key,
        id=key,
        agent_id=key,
        name=record.name,
        role=record.role,
        deleted=True,
        deleted_at=now,
        updated_at=now,
    )
    children = [item for item in records if item.parent_id == key]
    for child in children:
        updated = child.model_copy(update={"parent_id": record.parent_id})
        await put_item(
            AGENT_REGISTRY_APP,
            child.agent_id,
            **serialize_record(updated),
            updated_at=now,
        )
    logger.info(
        "deleted agent registry record %s (reparented %d children)",
        key,
        len(children),
    )
    return True


async def save_agent_record(record: AgentRegistryRecord | dict[str, Any]) -> AgentRegistryRecord:
    """Validate and upsert an agent registry record in the configured backend."""
    if not isinstance(record, AgentRegistryRecord):
        record = AgentRegistryRecord.model_validate(record)
    existing = await list_agent_records(include_defaults=True)
    others = [item for item in existing if item.agent_id != record.agent_id]
    validate_registry([*others, record])
    if USE_POSTGRES:
        try:
            from agents_pg import (
                create_agent as pg_create,
                get_agent as pg_get,
                update_agent as pg_update,
            )
            existing_pg = await pg_get(record.agent_id)
            if existing_pg is None:
                await pg_create(record)
            else:
                await pg_update(record)
            return record
        except Exception as exc:  # noqa: BLE001
            logger.error("agent registry save failed for %s: %s", record.agent_id, exc)
            raise
    await put_item(
        AGENT_REGISTRY_APP,
        record.agent_id,
        **serialize_record(record),
        updated_at=_now(),
    )
    return record


async def seed_default_registry(
    *, dry_run: bool = False, overwrite: bool = False
) -> dict[str, Any]:
    """Seed default records into the configured backend without overwriting existing records."""
    if USE_POSTGRES:
        try:
            from agents_pg import seed_default_agents as pg_seed
            result = await pg_seed(overwrite=overwrite)
        except Exception as exc:  # noqa: BLE001
            logger.error("agent registry seed failed: %s", exc)
            raise
        return {
            "dry_run": dry_run,
            "overwrite": overwrite,
            "total_defaults": result["total_defaults"],
            "seeded": result["seeded"],
            "skipped": result["skipped"],
        }
    defaults = default_registry()
    seeded: list[str] = []
    skipped: list[str] = []
    for agent_id in sorted(defaults):
        record = defaults[agent_id]
        if not overwrite:
            try:
                doc = await get_item(AGENT_REGISTRY_APP, agent_id)
            except Exception as exc:  # noqa: BLE001 — fail soft per agent
                logger.warning(
                    "agent registry seed read failed for %s: %s", agent_id, exc
                )
                doc = None
            if doc is not None:
                skipped.append(agent_id)
                continue
        if dry_run:
            seeded.append(agent_id)
            continue
        try:
            await put_item(
                AGENT_REGISTRY_APP,
                agent_id,
                **serialize_record(record),
                updated_at=_now(),
            )
            seeded.append(agent_id)
        except Exception as exc:  # noqa: BLE001 — fail soft per agent
            logger.warning("agent registry seed failed for %s: %s", agent_id, exc)
            skipped.append(agent_id)
    return {
        "dry_run": dry_run,
        "overwrite": overwrite,
        "total_defaults": len(defaults),
        "seeded": seeded,
        "skipped": skipped,
    }


def _record_is_migrated(doc: dict[str, Any], record: AgentRegistryRecord) -> bool:
    """Return True when a stored document already has the full migrated schema."""
    expected = serialize_record(record)
    for key, value in expected.items():
        if key in MIGRATION_TIMESTAMP_FIELDS:
            continue
        if doc.get(key) != value:
            return False
    return True


async def migrate_existing_agents(
    *, dry_run: bool = False, overwrite: bool = False
) -> dict[str, Any]:
    """Migrate the 10 legacy agents from ROLE_CATALOG into the registry store.

    Existing documents are upgraded in place: custom name/role/reports_to
    (and any new-schema fields already present) are preserved while missing
    schema fields are filled from the legacy defaults. Records that already
    match the full schema are skipped unless ``overwrite=True``.
    """
    if USE_POSTGRES:
        try:
            from agents_pg import seed_default_agents as pg_seed, init_schema as pg_init
            pg_init()
            result = await pg_seed(overwrite=overwrite)
        except Exception as exc:  # noqa: BLE001
            logger.error("agent registry migration failed: %s", exc)
            raise
        return {
            "dry_run": dry_run,
            "overwrite": overwrite,
            "total": result["total_defaults"],
            "agent_ids": sorted(default_registry().keys()),
            "excluded": sorted(MIGRATION_EXCLUDED_AGENT_IDS),
            "migrated": result["seeded"],
            "skipped": result["skipped"],
            "failed": [],
            "validated": len(result["seeded"]),
        }
    records = migration_records()
    targets = sorted(records)
    validate_registry(list(records.values()))
    migrated: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []

    for agent_id in targets:
        default = records[agent_id]
        try:
            doc = await get_item(AGENT_REGISTRY_APP, agent_id)
        except Exception as exc:  # noqa: BLE001 — fail soft per agent
            logger.warning("agent registry migration read failed for %s: %s", agent_id, exc)
            failed.append({"agent_id": agent_id, "error": "read_failed"})
            continue
        if doc is not None and not isinstance(doc, dict):
            logger.warning("agent registry migration found malformed record %s", agent_id)
            failed.append({"agent_id": agent_id, "error": "malformed_record"})
            continue
        if overwrite or doc is None:
            record = default
        else:
            normalized = record_from_document(doc, fallback_id=agent_id)
            if normalized is None:
                logger.warning("agent registry migration could not normalize %s", agent_id)
                failed.append({"agent_id": agent_id, "error": "malformed_record"})
                continue
            if _record_is_migrated(doc, normalized):
                skipped.append(agent_id)
                continue
            record = normalized
        rehydrated = record_from_document(serialize_record(record), fallback_id=agent_id)
        if rehydrated != record:
            logger.warning("agent registry migration round-trip failed for %s", agent_id)
            failed.append(
                {"agent_id": agent_id, "error": "round_trip_validation_failed"}
            )
            continue
        if dry_run:
            migrated.append(agent_id)
            continue
        fields = {**serialize_record(record), "updated_at": _now()}
        if (
            isinstance(doc, dict)
            and isinstance(doc.get("created_at"), str)
            and doc["created_at"]
        ):
            fields["created_at"] = doc["created_at"]
        try:
            await put_item(AGENT_REGISTRY_APP, agent_id, **fields)
            migrated.append(agent_id)
        except Exception as exc:  # noqa: BLE001 — fail soft per agent
            logger.warning("agent registry migration write failed for %s: %s", agent_id, exc)
            failed.append({"agent_id": agent_id, "error": "write_failed"})

    return {
        "dry_run": dry_run,
        "overwrite": overwrite,
        "total": len(targets),
        "agent_ids": targets,
        "excluded": sorted(MIGRATION_EXCLUDED_AGENT_IDS),
        "migrated": migrated,
        "skipped": skipped,
        "failed": failed,
        "validated": len(targets) - len(failed),
    }
