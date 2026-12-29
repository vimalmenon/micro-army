"""Tests for the Postgres-backed agent registry backend (COM-43)."""

import asyncio
from unittest.mock import AsyncMock

import agent_registry as registry
import agents_pg
import pytest
from agent_registry import AgentRegistryRecord


def _record(
    agent_id: str = "custom-agent", parent_id: str | None = "oracle"
) -> AgentRegistryRecord:
    return AgentRegistryRecord(
        agent_id=agent_id,
        name="Custom Agent",
        role="Helper",
        responsibilities=["Do work"],
        parent_id=parent_id,
        profile_enabled=["admin"],
        objectives=[{"text": "Do work"}],
        lessons_enabled=True,
        inherits_objectives=True,
    )


def test_postgres_get_agent_record_delegates_and_falls_back(monkeypatch):
    monkeypatch.setattr(registry, "USE_POSTGRES", True)
    record = _record()
    pg_get = AsyncMock(return_value=record)
    monkeypatch.setattr(agents_pg, "get_agent", pg_get)

    assert asyncio.run(registry.get_agent_record(" custom-agent ")) == record
    pg_get.assert_awaited_once_with("custom-agent")

    pg_get.return_value = None
    fallback = asyncio.run(registry.get_agent_record("oracle"))
    assert fallback is not None
    assert fallback.agent_id == "oracle"
    assert (
        asyncio.run(registry.get_agent_record("missing", include_defaults=False))
        is None
    )

    pg_get.side_effect = RuntimeError("db down")
    assert asyncio.run(registry.get_agent_record("oracle")).agent_id == "oracle"


def test_postgres_list_agent_records_merges_defaults_filters_and_fails_soft(
    monkeypatch,
):
    monkeypatch.setattr(registry, "USE_POSTGRES", True)
    custom = _record("custom-agent")
    pg_list = AsyncMock(return_value=[custom])
    monkeypatch.setattr(agents_pg, "list_agents", pg_list)

    records = asyncio.run(registry.list_agent_records())
    ids = [record.agent_id for record in records]
    assert "custom-agent" in ids
    assert "oracle" in ids
    assert ids == sorted(ids)
    pg_list.assert_awaited_once_with(include_deleted=False)

    stored_only = asyncio.run(registry.list_agent_records(include_defaults=False))
    assert [record.agent_id for record in stored_only] == ["custom-agent"]

    profile_records = asyncio.run(registry.list_agent_records(profile="vimalmenon"))
    assert profile_records
    assert all("vimalmenon" in record.profile_enabled for record in profile_records)

    pg_list.side_effect = RuntimeError("pg down")
    defaults = asyncio.run(registry.list_agent_records())
    assert "oracle" in {record.agent_id for record in defaults}


def test_postgres_delete_agent_record_delegates_and_logs_errors(monkeypatch):
    monkeypatch.setattr(registry, "USE_POSTGRES", True)
    pg_delete = AsyncMock(return_value=True)
    monkeypatch.setattr(agents_pg, "delete_agent", pg_delete)

    assert asyncio.run(registry.delete_agent_record("oracle")) is True
    pg_delete.assert_awaited_once_with("oracle")

    pg_delete.return_value = False
    assert asyncio.run(registry.delete_agent_record("ghost")) is False

    pg_delete.side_effect = RuntimeError("delete failed")
    with pytest.raises(RuntimeError):
        asyncio.run(registry.delete_agent_record("oracle"))


def test_postgres_save_agent_record_creates_updates_and_propagates_errors(monkeypatch):
    monkeypatch.setattr(registry, "USE_POSTGRES", True)
    record = _record()
    pg_get = AsyncMock(return_value=None)
    pg_create = AsyncMock(return_value=record)
    pg_update = AsyncMock(return_value=record)
    monkeypatch.setattr(agents_pg, "get_agent", pg_get)
    monkeypatch.setattr(agents_pg, "create_agent", pg_create)
    monkeypatch.setattr(agents_pg, "update_agent", pg_update)
    monkeypatch.setattr(agents_pg, "list_agents", AsyncMock(return_value=[]))

    assert asyncio.run(registry.save_agent_record(record)) == record
    pg_create.assert_awaited_once_with(record)

    pg_get.return_value = record
    assert asyncio.run(registry.save_agent_record(record.model_dump())) == record
    pg_update.assert_awaited_once_with(record)

    with pytest.raises(ValueError):
        asyncio.run(
            registry.save_agent_record(
                {"agent_id": "bad", "name": "Bad", "role": "x", "parent_id": "ghost"}
            )
        )

    pg_create.side_effect = RuntimeError("insert failed")
    pg_get.return_value = None
    with pytest.raises(RuntimeError):
        asyncio.run(registry.save_agent_record(record))


def test_postgres_seed_and_migrate_delegate_to_agents_pg(monkeypatch):
    monkeypatch.setattr(registry, "USE_POSTGRES", True)
    pg_seed = AsyncMock(
        return_value={"total_defaults": 10, "seeded": ["oracle"], "skipped": ["seo"]}
    )
    calls = []

    def fake_init():
        calls.append("init")

    monkeypatch.setattr(agents_pg, "seed_default_agents", pg_seed)
    monkeypatch.setattr(agents_pg, "init_schema", fake_init)

    seeded = asyncio.run(registry.seed_default_registry(overwrite=True))
    assert seeded == {
        "dry_run": False,
        "overwrite": True,
        "total_defaults": 10,
        "seeded": ["oracle"],
        "skipped": ["seo"],
    }
    pg_seed.assert_awaited_once_with(overwrite=True)

    migration = asyncio.run(registry.migrate_existing_agents())
    assert calls == ["init"]
    assert migration["total"] == 10
    assert migration["excluded"] == ["quality-assurance"]
    assert migration["migrated"] == ["oracle"]
    assert migration["skipped"] == ["seo"]
    assert migration["validated"] == 1

    pg_seed.side_effect = RuntimeError("seed failed")
    with pytest.raises(RuntimeError):
        asyncio.run(registry.seed_default_registry())
    with pytest.raises(RuntimeError):
        asyncio.run(registry.migrate_existing_agents())


def test_postgres_backend_flag_follows_database_url(monkeypatch):
    from config import settings

    assert registry.USE_POSTGRES == bool(settings.database_url)
