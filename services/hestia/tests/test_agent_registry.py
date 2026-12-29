"""Tests for the configurable agent registry schema/store (COM-32)."""

import asyncio
from unittest.mock import AsyncMock, patch

import agent_registry as registry
import pytest
from agent_objectives import ROLE_CATALOG, ROLE_HIERARCHY
from agent_registry import AgentRegistryRecord
from athena_client import UpstreamError
from config import settings
from pydantic import ValidationError
from shared.profiles import STORY_PROFILES


def test_agent_registry_record_schema_fields():
    assert set(registry.AgentRegistryRecord.model_fields) == {
        "agent_id",
        "name",
        "role",
        "responsibilities",
        "parent_id",
        "profile_enabled",
        "objectives",
        "lessons_enabled",
        "inherits_objectives",
    }


def test_agent_registry_record_defaults_and_validation():
    record = registry.AgentRegistryRecord(
        agent_id=" oracle ",
        name=" Oracle ",
        role=" Decision-maker ",
        responsibilities=["Apply guidelines", "  ", 3],
        profile_enabled=["admin", "admin", " seo "],
        objectives=[{"text": "Apply guidelines"}, "Ship safely", {"text": " "}],
    )
    assert record.agent_id == "oracle"
    assert record.name == "Oracle"
    assert record.role == "Decision-maker"
    assert record.responsibilities == ["Apply guidelines"]
    assert record.parent_id is None
    assert record.profile_enabled == ["admin", "seo"]
    assert record.objectives == [
        {"text": "Apply guidelines"},
        {"text": "Ship safely"},
    ]
    assert record.lessons_enabled is True

    default_profiles = registry.AgentRegistryRecord(agent_id="x", name="X", role="R")
    assert default_profiles.profile_enabled == list(STORY_PROFILES)
    empty_profiles = registry.AgentRegistryRecord(
        agent_id="x", name="X", role="R", profile_enabled=[]
    )
    assert empty_profiles.profile_enabled == list(STORY_PROFILES)

    with pytest.raises(ValidationError):
        registry.AgentRegistryRecord(agent_id=" ", name="X", role="R")
    with pytest.raises(ValidationError):
        registry.AgentRegistryRecord(agent_id="x", name="", role="R")
    with pytest.raises(ValidationError):
        registry.AgentRegistryRecord(agent_id="x", name="X", role="R", lessons_enabled="yes")


def test_default_registry_covers_legacy_catalog_and_hierarchy():
    defaults = registry.default_registry()
    assert set(defaults) == set(ROLE_CATALOG)
    for agent_id, record in defaults.items():
        assert record.agent_id == agent_id
        assert record.name == ROLE_CATALOG[agent_id]["name"]
        assert record.role == ROLE_CATALOG[agent_id]["role"]
        assert record.parent_id == ROLE_HIERARCHY.get(agent_id)
        assert record.responsibilities
        assert record.objectives
        assert record.profile_enabled  # non-empty
        assert all(profile in STORY_PROFILES for profile in record.profile_enabled)
        assert record.lessons_enabled is True
    assert defaults["oracle"].parent_id is None
    assert defaults["product-owner"].parent_id == "oracle"
    assert defaults["code-analyst"].parent_id == "product-owner"
    assert defaults["seo"].parent_id == "product-owner"
    assert defaults["quality-assurance"].parent_id == "oracle"
    assert registry.default_record("po").agent_id == "product-owner"
    assert registry.default_record("missing") is None


def test_record_from_document_maps_legacy_and_new_fields():
    legacy = registry.record_from_document(
        {
            "id": "po",
            "name": "Product Owner Legacy",
            "role": "Backlog ownership",
            "reports_to": "oracle",
        },
        fallback_id="po",
    )
    assert legacy is not None
    assert legacy.agent_id == "product-owner"
    assert legacy.name == "Product Owner Legacy"
    assert legacy.role == "Backlog ownership"
    assert legacy.parent_id == "oracle"
    assert legacy.responsibilities
    assert legacy.profile_enabled == list(STORY_PROFILES)
    assert legacy.lessons_enabled is True

    legacy_no_parent = registry.record_from_document(
        {"id": "product-owner", "name": "PO", "role": "Role", "reports_to": None}
    )
    assert legacy_no_parent is not None
    assert legacy_no_parent.parent_id == "oracle"  # default hierarchy fallback

    new = registry.record_from_document(
        {
            "agent_id": "seo",
            "name": "SEO Agent",
            "role": "SEO",
            "responsibilities": ["Audit pages"],
            "parent_id": "oracle",
            "profile_enabled": ["completeautomate"],
            "objectives": [{"text": "Grow organic traffic"}],
            "lessons_enabled": False,
        }
    )
    assert new is not None
    assert new.parent_id == "oracle"
    assert new.responsibilities == ["Audit pages"]
    assert new.profile_enabled == ["completeautomate"]
    assert new.objectives == [{"text": "Grow organic traffic"}]
    assert new.lessons_enabled is False

    custom = registry.record_from_document(
        {
            "agent_id": "custom-agent",
            "name": "Custom",
            "role": "Custom role",
            "parent_id": None,
        }
    )
    assert custom is not None
    assert custom.agent_id == "custom-agent"
    assert custom.responsibilities == []

    assert registry.record_from_document(None) is None
    assert registry.record_from_document({"id": "x"}) is None
    assert registry.record_from_document({"name": "No id", "role": "R"}) is None


def test_serialize_record_mirrors_legacy_keys():
    record = registry.default_record("product-owner")
    payload = registry.serialize_record(record)
    assert payload["agent_id"] == "product-owner"
    assert payload["id"] == "product-owner"
    assert payload["parent_id"] == "oracle"
    assert payload["reports_to"] == "oracle"
    assert payload["responsibilities"] == record.responsibilities
    assert payload["profile_enabled"] == record.profile_enabled
    assert payload["objectives"] == record.objectives
    assert payload["lessons_enabled"] is True


def test_validate_registry_rejects_unknown_parent_self_parent_and_cycles():
    good = list(registry.default_registry().values())
    registry.validate_registry(good)
    registry.validate_registry([])

    unknown_parent = registry.AgentRegistryRecord(
        agent_id="x", name="X", role="R", parent_id="ghost"
    )
    with pytest.raises(ValueError, match="unknown parent ghost"):
        registry.validate_registry([unknown_parent])

    self_parent = registry.AgentRegistryRecord(
        agent_id="x", name="X", role="R", parent_id="x"
    )
    with pytest.raises(ValueError, match="cannot be its own parent"):
        registry.validate_registry([self_parent])

    a = registry.AgentRegistryRecord(agent_id="a", name="A", role="R", parent_id="b")
    b = registry.AgentRegistryRecord(agent_id="b", name="B", role="R", parent_id="a")
    with pytest.raises(ValueError, match="cycle"):
        registry.validate_registry([a, b])


def test_list_agent_records_filters_by_profile(monkeypatch):
    monkeypatch.setattr(registry, "query_items", AsyncMock(return_value=[]))
    all_records = asyncio.run(registry.list_agent_records())
    assert len(all_records) == len(ROLE_CATALOG)

    admin_only = asyncio.run(registry.list_agent_records(profile="admin"))
    assert all("admin" in record.profile_enabled for record in admin_only)
    admin_ids = [record.agent_id for record in admin_only]
    assert "seo" not in admin_ids
    assert "product-owner" in admin_ids

    completeautomate_only = asyncio.run(registry.list_agent_records(profile="completeautomate"))
    completeautomate_ids = [record.agent_id for record in completeautomate_only]
    assert "seo" in completeautomate_ids
    assert "product-owner" in completeautomate_ids
    assert "blog-writer" not in completeautomate_ids

    vimalmenon_only = asyncio.run(registry.list_agent_records(profile="vimalmenon"))
    vimalmenon_ids = [record.agent_id for record in vimalmenon_only]
    assert "blog-writer" in vimalmenon_ids
    assert "seo" in vimalmenon_ids

    empty = asyncio.run(registry.list_agent_records(profile="nonexistent"))
    assert empty == []

    whitespace = asyncio.run(registry.list_agent_records(profile="  ADMIN  "))
    assert len(whitespace) == len(admin_only)


def test_get_agent_record_reads_store_falls_back_to_defaults(monkeypatch):
    stored = {
        "agent_id": "oracle",
        "name": "Oracle Custom",
        "role": "Decision-maker",
        "parent_id": None,
        "profile_enabled": ["admin"],
        "lessons_enabled": False,
    }
    get_item = AsyncMock(return_value=stored)
    monkeypatch.setattr(registry, "get_item", get_item)
    record = asyncio.run(registry.get_agent_record("oracle"))
    assert record.name == "Oracle Custom"
    assert record.profile_enabled == ["admin"]
    assert record.lessons_enabled is False
    get_item.assert_awaited_once_with("agents", "oracle")

    monkeypatch.setattr(registry, "get_item", AsyncMock(return_value=None))
    fallback = asyncio.run(registry.get_agent_record("oracle"))
    assert fallback.name == ROLE_CATALOG["oracle"]["name"]

    monkeypatch.setattr(registry, "get_item", AsyncMock(side_effect=RuntimeError("down")))
    fail_soft = asyncio.run(registry.get_agent_record("oracle"))
    assert fail_soft.agent_id == "oracle"

    unknown = asyncio.run(registry.get_agent_record("unknown"))
    assert unknown is None
    no_defaults = asyncio.run(
        registry.get_agent_record("oracle", include_defaults=False)
    )
    assert no_defaults is None


def test_list_agent_records_merges_defaults_overridden_by_store(monkeypatch):
    items = [
        {"id": "product-owner", "name": "PO Custom", "role": "Role", "reports_to": "oracle"},
        {"agent_id": "custom-agent", "name": "Custom", "role": "Role"},
        {"id": "broken", "name": "", "role": ""},
    ]
    monkeypatch.setattr(registry, "query_items", AsyncMock(return_value=items))
    records = asyncio.run(registry.list_agent_records())
    by_id = {record.agent_id: record for record in records}
    assert "oracle" in by_id  # defaults preserved
    assert by_id["product-owner"].name == "PO Custom"
    assert "custom-agent" in by_id
    assert [record.agent_id for record in records] == sorted(by_id)

    stored_only = asyncio.run(registry.list_agent_records(include_defaults=False))
    assert {record.agent_id for record in stored_only} == {"product-owner", "custom-agent"}

    monkeypatch.setattr(registry, "query_items", AsyncMock(side_effect=RuntimeError("down")))
    fallback = asyncio.run(registry.list_agent_records())
    assert {record.agent_id for record in fallback} == set(ROLE_CATALOG)


def test_save_agent_record_validates_hierarchy_and_upserts(monkeypatch):
    monkeypatch.setattr(
        registry,
        "list_agent_records",
        AsyncMock(return_value=list(registry.default_registry().values())),
    )
    put_item = AsyncMock(return_value={})
    monkeypatch.setattr(registry, "put_item", put_item)
    record = registry.AgentRegistryRecord(
        agent_id="custom-agent",
        name="Custom",
        role="Custom role",
        responsibilities=["Do work"],
        parent_id="oracle",
        profile_enabled=["admin"],
        objectives=[{"text": "Ship"}],
        lessons_enabled=True,
    )
    saved = asyncio.run(registry.save_agent_record(record))
    assert saved == record
    args, kwargs = put_item.await_args
    assert args == ("agents", "custom-agent")
    assert kwargs["agent_id"] == "custom-agent"
    assert kwargs["id"] == "custom-agent"
    assert kwargs["parent_id"] == "oracle"
    assert kwargs["reports_to"] == "oracle"
    assert kwargs["responsibilities"] == ["Do work"]
    assert kwargs["profile_enabled"] == ["admin"]
    assert kwargs["objectives"] == [{"text": "Ship"}]
    assert kwargs["lessons_enabled"] is True
    assert "updated_at" in kwargs

    bad = registry.AgentRegistryRecord(
        agent_id="bad", name="Bad", role="R", parent_id="ghost"
    )
    with pytest.raises(ValueError, match="unknown parent ghost"):
        asyncio.run(registry.save_agent_record(bad))
    assert put_item.await_count == 1

    cycle = registry.default_record("oracle")
    cycle = cycle.model_copy(update={"parent_id": "product-owner"})
    with pytest.raises(ValueError, match="cycle"):
        asyncio.run(registry.save_agent_record(cycle))


def test_seed_default_registry_dry_run_skip_overwrite_and_failures(monkeypatch):
    async def get_item(app, agent_id):
        if agent_id == "oracle":
            return {"id": "oracle", "name": "Oracle", "role": "Role"}
        if agent_id == "seo":
            raise RuntimeError("read down")
        return None

    put_item = AsyncMock()
    monkeypatch.setattr(registry, "get_item", get_item)
    monkeypatch.setattr(registry, "put_item", put_item)

    dry = asyncio.run(registry.seed_default_registry(dry_run=True))
    assert dry["dry_run"] is True
    assert "oracle" in dry["skipped"]
    assert "seo" not in dry["skipped"]
    assert len(dry["seeded"]) == len(ROLE_CATALOG) - 1
    put_item.assert_not_awaited()

    result = asyncio.run(registry.seed_default_registry())
    assert "oracle" in result["skipped"]
    assert "seo" in result["seeded"]
    assert result["total_defaults"] == len(ROLE_CATALOG)
    assert put_item.await_count == len(result["seeded"])

    put_item.reset_mock()
    put_item.side_effect = RuntimeError("write down")
    failed = asyncio.run(registry.seed_default_registry(overwrite=True))
    assert failed["seeded"] == [] or all(item == "oracle" for item in failed["seeded"])
    assert "seo" in failed["skipped"]
    assert put_item.await_count == len(ROLE_CATALOG)


def test_agent_registry_endpoints(client, admin_headers, monkeypatch):
    record = registry.default_record("product-owner")
    with patch(
        "src.main.list_agent_records",
        AsyncMock(return_value=[record]),
    ) as list_records:
        response = client.get("/api/v1/agent-registry/records", headers=admin_headers)
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["agent_id"] == "product-owner"
    assert items[0]["parent_id"] == "oracle"
    assert items[0]["responsibilities"]
    assert items[0]["profile_enabled"]
    assert items[0]["lessons_enabled"] is True
    list_records.assert_awaited_once_with(profile=None)

    with patch(
        "src.main.list_agent_records",
        AsyncMock(return_value=[]),
    ) as list_records:
        filtered = client.get(
            "/api/v1/agent-registry/records?profile=completeautomate",
            headers=admin_headers,
        )
    assert filtered.status_code == 200
    assert filtered.json()["items"] == []
    list_records.assert_awaited_once_with(profile="completeautomate")

    with patch("src.main.get_agent_record", AsyncMock(return_value=record)):
        found = client.get(
            "/api/v1/agent-registry/records/product-owner", headers=admin_headers
        )
    assert found.status_code == 200
    assert found.json()["agent_id"] == "product-owner"

    with patch("src.main.get_agent_record", AsyncMock(return_value=None)):
        missing = client.get(
            "/api/v1/agent-registry/records/ghost", headers=admin_headers
        )
    assert missing.status_code == 404

    payload = record.model_dump()
    with patch("src.main.save_agent_record", AsyncMock(return_value=record)) as save:
        put = client.put(
            "/api/v1/agent-registry/records/product-owner",
            headers=admin_headers,
            json=payload,
        )
    assert put.status_code == 200
    save.assert_awaited_once()
    assert save.await_args.args[0].agent_id == "product-owner"

    with patch(
        "src.main.save_agent_record",
        AsyncMock(side_effect=ValueError("unknown parent ghost")),
    ):
        bad = client.put(
            "/api/v1/agent-registry/records/product-owner",
            headers=admin_headers,
            json={**payload, "parent_id": "ghost"},
        )
    assert bad.status_code == 400

    monkeypatch.setattr(settings, "api_key", "internal-secret")
    with patch(
        "src.main.seed_default_registry",
        AsyncMock(return_value={"seeded": [], "skipped": [], "dry_run": True}),
    ) as seed:
        seeded = client.post(
            "/api/v1/internal/agent-registry/seed?dry_run=true",
            headers={"X-API-Key": "internal-secret"},
        )
    assert seeded.status_code == 200
    seed.assert_awaited_once_with(dry_run=True, overwrite=False)
    assert (
        client.post("/api/v1/internal/agent-registry/seed", json={}).status_code == 401
    )

    with patch(
        "src.main.delete_agent_record", AsyncMock(return_value=True)
    ) as delete:
        removed = client.delete(
            "/api/v1/agent-registry/records/product-owner", headers=admin_headers
        )
    assert removed.status_code == 200
    assert removed.json() == {"deleted": True, "agent_id": "product-owner"}
    delete.assert_awaited_once_with("product-owner")

    with patch("src.main.delete_agent_record", AsyncMock(return_value=False)):
        missing = client.delete(
            "/api/v1/agent-registry/records/ghost", headers=admin_headers
        )
    assert missing.status_code == 404

    with patch(
        "src.main.delete_agent_record",
        AsyncMock(side_effect=ValueError("has children")),
    ):
        invalid = client.delete(
            "/api/v1/agent-registry/records/oracle", headers=admin_headers
        )
    assert invalid.status_code == 400

    with patch(
        "src.main.delete_agent_record",
        AsyncMock(side_effect=UpstreamError("clio down")),
    ):
        failed = client.delete(
            "/api/v1/agent-registry/records/oracle", headers=admin_headers
        )
    assert failed.status_code == 502
