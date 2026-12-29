"""Tests for migrating the 11 legacy agents into the registry (COM-37)."""

import asyncio
from unittest.mock import AsyncMock, patch

import agent_registry as registry
import pytest
from agent_objectives import ROLE_CATALOG, ROLE_HIERARCHY
from config import settings
from shared.profiles import STORY_PROFILES


def test_migration_targets_exclude_qa_and_match_legacy_catalog():
    targets = registry.migration_agent_ids()
    assert len(targets) == 10
    assert "quality-assurance" not in targets
    assert targets == sorted(set(ROLE_CATALOG) - {"quality-assurance"})

    records = registry.migration_records()
    assert sorted(records) == targets
    for agent_id, record in records.items():
        legacy = ROLE_CATALOG[agent_id]
        assert record.agent_id == agent_id
        assert record.name == legacy["name"]
        assert record.role == legacy["role"]
        assert record.responsibilities == list(legacy["responsibilities"])
        assert record.parent_id == ROLE_HIERARCHY.get(agent_id)
        assert record.objectives
        assert record.lessons_enabled is True
        assert record.inherits_objectives is True
        assert record.profile_enabled
        assert all(p in STORY_PROFILES for p in record.profile_enabled)
    # Profile-aware defaults from COM-35 survive the migration.
    assert records["seo"].profile_enabled == ["completeautomate", "vimalmenon"]
    assert records["blog-writer"].profile_enabled == ["vimalmenon"]
    assert records["oracle"].parent_id is None
    assert records["code-analyst"].parent_id == "product-owner"

    # Backward compatibility: qa remains resolvable from the legacy catalog.
    qa = registry.default_record("quality-assurance")
    assert qa is not None and qa.name == "Quality Assurance"
    assert "quality-assurance" in registry.default_registry()


def test_migrate_writes_all_eleven_agents_with_round_trip_validation(monkeypatch):
    store: dict[str, dict] = {}

    async def fake_get_item(app, agent_id):
        assert app == "agents"
        return store.get(agent_id)

    async def fake_put_item(app, id_, **fields):
        assert app == "agents"
        store[id_] = {"app": app, "id": id_, **fields}
        return store[id_]

    monkeypatch.setattr(registry, "get_item", fake_get_item)
    monkeypatch.setattr(registry, "put_item", fake_put_item)

    result = asyncio.run(registry.migrate_existing_agents())

    assert result["dry_run"] is False
    assert result["total"] == 10
    assert result["excluded"] == ["quality-assurance"]
    assert result["migrated"] == registry.migration_agent_ids()
    assert result["skipped"] == []
    assert result["failed"] == []
    assert result["validated"] == 10
    assert set(store) == set(registry.migration_agent_ids())
    assert "quality-assurance" not in store

    for agent_id in registry.migration_agent_ids():
        doc = store[agent_id]
        assert doc["agent_id"] == agent_id
        assert doc["id"] == agent_id  # legacy mirror
        assert doc["reports_to"] == ROLE_HIERARCHY.get(agent_id)
        assert doc["parent_id"] == ROLE_HIERARCHY.get(agent_id)
        assert doc["name"] == ROLE_CATALOG[agent_id]["name"]
        assert doc["role"] == ROLE_CATALOG[agent_id]["role"]
        assert doc["responsibilities"] == list(
            ROLE_CATALOG[agent_id]["responsibilities"]
        )
        assert doc["objectives"]
        assert doc["lessons_enabled"] is True
        assert doc["inherits_objectives"] is True
        assert doc["updated_at"]

        record = registry.record_from_document(doc)
        assert record == registry.default_record(agent_id)

    # Registry read path works for every migrated agent.
    async def check_reads():
        for agent_id in registry.migration_agent_ids():
            record = await registry.get_agent_record(agent_id, include_defaults=False)
            assert record == registry.default_record(agent_id)
        # qa is still served from the legacy fallback.
        qa = await registry.get_agent_record("quality-assurance", include_defaults=True)
        assert qa is not None and qa.name == "Quality Assurance"

    asyncio.run(check_reads())


def test_migrate_upgrades_legacy_docs_preserving_custom_values(monkeypatch):
    custom_created = "2025-12-01T00:00:00+00:00"
    existing = {
        "seo": {
            "id": "seo",
            "name": "SEO Custom Name",
            "role": "Custom SEO role",
            "reports_to": "product-owner",
            "created_at": custom_created,
        }
    }
    put_calls = {}

    async def fake_get_item(app, agent_id):
        return existing.get(agent_id)

    async def fake_put_item(app, id_, **fields):
        put_calls[id_] = fields
        existing[id_] = {"app": app, "id": id_, **fields}
        return existing[id_]

    monkeypatch.setattr(registry, "get_item", fake_get_item)
    monkeypatch.setattr(registry, "put_item", fake_put_item)

    result = asyncio.run(registry.migrate_existing_agents())

    assert "seo" in result["migrated"]
    assert len(result["migrated"]) == 11
    seo = put_calls["seo"]
    assert seo["name"] == "SEO Custom Name"
    assert seo["role"] == "Custom SEO role"
    assert seo["parent_id"] == "product-owner"
    assert seo["reports_to"] == "product-owner"
    assert seo["responsibilities"] == list(ROLE_CATALOG["seo"]["responsibilities"])
    assert seo["profile_enabled"] == ["completeautomate", "vimalmenon"]
    assert seo["created_at"] == custom_created
    assert seo["objectives"]
    assert seo["lessons_enabled"] is True
    assert seo["inherits_objectives"] is True


def test_migrate_skips_already_migrated_and_overwrite_resets(monkeypatch):
    store: dict[str, dict] = {}

    async def fake_get_item(app, agent_id):
        return store.get(agent_id)

    async def fake_put_item(app, id_, **fields):
        store[id_] = {"app": app, "id": id_, **fields}
        return store[id_]

    monkeypatch.setattr(registry, "get_item", fake_get_item)
    monkeypatch.setattr(registry, "put_item", fake_put_item)

    asyncio.run(registry.migrate_existing_agents())
    assert len(store) == 11

    second = asyncio.run(registry.migrate_existing_agents())
    assert second["migrated"] == []
    assert second["skipped"] == registry.migration_agent_ids()
    assert second["failed"] == []
    assert second["validated"] == 11

    # Customize one migrated record; a normal re-run preserves it.
    store["seo"]["name"] = "Renamed SEO"
    third = asyncio.run(registry.migrate_existing_agents())
    assert third["migrated"] == []
    assert third["skipped"] == registry.migration_agent_ids()
    assert store["seo"]["name"] == "Renamed SEO"

    # overwrite=True forces the legacy default record back.
    over = asyncio.run(registry.migrate_existing_agents(overwrite=True))
    assert over["migrated"] == registry.migration_agent_ids()
    assert over["skipped"] == []
    assert store["seo"]["name"] == ROLE_CATALOG["seo"]["name"]


def test_migrate_dry_run_does_not_write(monkeypatch):
    put_item = AsyncMock()
    monkeypatch.setattr(registry, "get_item", AsyncMock(return_value=None))
    monkeypatch.setattr(registry, "put_item", put_item)

    result = asyncio.run(registry.migrate_existing_agents(dry_run=True))

    assert result["dry_run"] is True
    assert result["migrated"] == registry.migration_agent_ids()
    assert result["skipped"] == []
    assert result["failed"] == []
    put_item.assert_not_awaited()


def test_migrate_fail_soft_on_read_malformed_and_write_errors(monkeypatch):
    async def fake_get_item(app, agent_id):
        if agent_id == "oracle":
            raise RuntimeError("clio down")
        if agent_id == "seo":
            return "not-a-dict"
        return None

    async def fake_put_item(app, id_, **fields):
        if id_ == "product-owner":
            raise RuntimeError("write failed")
        return fields

    monkeypatch.setattr(registry, "get_item", fake_get_item)
    monkeypatch.setattr(registry, "put_item", fake_put_item)

    result = asyncio.run(registry.migrate_existing_agents())

    assert result["total"] == 11
    assert result["validated"] == 8
    failed = {item["agent_id"]: item["error"] for item in result["failed"]}
    assert failed == {
        "oracle": "read_failed",
        "seo": "malformed_record",
        "product-owner": "write_failed",
    }
    assert len(result["migrated"]) == 8
    assert "oracle" not in result["migrated"]
    assert "seo" not in result["migrated"]
    assert "product-owner" not in result["migrated"]


def test_migrate_fail_soft_on_round_trip_validation_error(monkeypatch):
    original = registry.record_from_document

    def flaky(doc, fallback_id=None):
        if fallback_id == "seo" or (
            isinstance(doc, dict) and doc.get("agent_id") == "seo"
        ):
            return None
        return original(doc, fallback_id=fallback_id)

    monkeypatch.setattr(registry, "get_item", AsyncMock(return_value=None))
    put_item = AsyncMock(return_value={})
    monkeypatch.setattr(registry, "put_item", put_item)
    monkeypatch.setattr(registry, "record_from_document", flaky)

    result = asyncio.run(registry.migrate_existing_agents())

    failed = {item["agent_id"]: item["error"] for item in result["failed"]}
    assert failed["seo"] == "round_trip_validation_failed"
    assert len(result["migrated"]) == 10


def test_migration_endpoint_requires_internal_key(client, monkeypatch):
    monkeypatch.setattr(settings, "api_key", "internal-secret")
    summary = {"migrated": [], "skipped": [], "failed": [], "total": 11}
    with patch(
        "src.main.migrate_existing_agents", AsyncMock(return_value=summary)
    ) as migrate:
        ok = client.post(
            "/api/v1/internal/agent-registry/migrate?dry_run=true",
            headers={"X-API-Key": "internal-secret"},
        )
    assert ok.status_code == 200
    assert ok.json() == summary
    migrate.assert_awaited_once_with(dry_run=True, overwrite=False)
    assert client.post("/api/v1/internal/agent-registry/migrate", json={}).status_code == 401

    with patch(
        "src.main.migrate_existing_agents", AsyncMock(side_effect=ValueError("bad"))
    ):
        bad = client.post(
            "/api/v1/internal/agent-registry/migrate",
            headers={"X-API-Key": "internal-secret"},
        )
    assert bad.status_code == 400


def test_startup_migration_setting_defaults_true_and_honours_env(monkeypatch):
    from config import Settings

    monkeypatch.delenv("AGENT_REGISTRY_MIGRATE_ON_STARTUP", raising=False)
    assert Settings().agent_registry_migrate_on_startup is True
    monkeypatch.setenv("AGENT_REGISTRY_MIGRATE_ON_STARTUP", "false")
    assert Settings().agent_registry_migrate_on_startup is False
