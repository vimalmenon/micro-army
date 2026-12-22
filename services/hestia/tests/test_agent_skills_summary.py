import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import agent_skills as store
import pytest
from athena_client import UpstreamError

EMPTY_COUNTS = {"created": 0, "enhanced": 0, "shared": 0, "inherited": 0}
SUMMARY_PATH = "/api/v1/agent-skills/po/summary"


@pytest.fixture
def documents(monkeypatch):
    docs = {}

    async def get(app, key):
        return deepcopy(docs.get((app, key)))

    async def put(app, key, **fields):
        docs[app, key] = {"id": key, **deepcopy(fields)}

    async def query(app):
        return [
            deepcopy(doc) for (namespace, _), doc in docs.items() if app == namespace
        ]

    monkeypatch.setattr(store, "get_item", get)
    monkeypatch.setattr(store, "put_item", put)
    monkeypatch.setattr(store, "query_items", query)
    monkeypatch.setattr(
        store.scope_profiles, "get_profile", AsyncMock(return_value=None)
    )
    return docs


def test_summary_classifies_created_enhanced_and_shared(documents):
    async def run():
        role = await store.add_skill("po", "Role", "body", description="Description")
        for scope in ("profile", "profile_role"):
            await store.add_skill("po", scope, "body", scope=scope, profile_id="p")
        await store.add_skill("po", "Editor authored", "body", actor="editor")
        revised = await store.add_skill("po", "Revised", "body")
        await store.update_skill("po", revised["id"], description="New")
        digest = await store.add_skill("po", "Digest", "body", digest_run_id="run")
        retired = await store.add_skill("po", "Archived v2", "body")
        await store.retire_skill("po", retired["id"])
        await store.add_skill("po", "Archived v1", "body")
        documents[store.AGENT_SKILLS_APP, "po"]["skills"][-1]["status"] = "retired"

        for agent, name in (("po", "Shared PO"), ("dev", "Shared Dev")):
            await store.add_skill(agent, name, "body", scope="shared")
        retired_shared = await store.add_skill(
            "po", "Archived shared", "body", scope="shared"
        )
        await store.retire_skill("po", retired_shared["id"], scope="shared")
        shared_doc = documents[store.AGENT_SKILLS_APP, "shared"]
        documents[store.AGENT_SKILLS_APP, "duplicate"] = shared_doc
        documents[store.AGENT_SKILLS_APP, "malformed"] = {
            "id": [],
            "skills": [None, {}],
        }

        summary = await store.get_agent_skill_summary(" po ")
        assert summary["counts"] == {
            "created": 3,
            "enhanced": 2,
            "shared": 2,
            "inherited": 5,
        }
        assert {item["scope"] for item in summary["created"]} == {
            "role",
            "profile",
            "profile_role",
        }
        created_role = next(
            item for item in summary["created"] if item["scope"] == "role"
        )
        fields = ("id", "name", "description", "scope", "created_at")
        assert {field: created_role[field] for field in fields} == {
            field: role[field] for field in fields
        }
        assert [
            (item["id"], item["version"], item["digest_run_id"])
            for item in summary["enhanced"][""]
        ] == [
            (digest["id"], 1, "run"),
            (revised["id"], 2, ""),
        ]
        assert [(item["name"], item["scope"]) for item in summary["shared"]] == [
            ("Shared Dev", "shared"),
            ("Shared PO", "shared"),
        ]
        assert all(
            "content" not in item for item in summary["created"] + summary["shared"]
        )
        assert {item["scope"] for item in summary["inherited"]} == {"role", "shared"}

    asyncio.run(run())


def test_summary_groups_enhancements_and_selects_latest_run(documents, monkeypatch):
    async def run():
        p = await store.add_skill(
            "po", "P", "body", profile_id="p", version=2, digest_run_id="run-p"
        )
        q = await store.add_skill("po", "Q", "body", scope="profile", profile_id="q")
        q_stored = documents[store.AGENT_SKILLS_APP, "profile:q"]["skills"][0]
        q_stored["history"].extend(
            [
                {"digest_run_id": "older"},
                {"digest_run_id": "run-q"},
            ]
        )
        q_stored["updated_at"] = "2026-01-03T00:00:00Z"
        role = await store.add_skill("po", "Role", "body", digest_run_id="run-role")
        await store.add_skill("dev", "Other agent", "body", digest_run_id="run-dev")
        documents[store.AGENT_SKILLS_APP, "dev"]["skills"][0][
            "updated_at"
        ] = "2026-01-04T00:00:00Z"

        summary = await store.get_agent_skill_summary("po", "unknown", profile=" Q ")
        assert summary["profile_id"] == summary["profile"] == "q"
        assert list(summary["enhanced"]) == ["", "p", "q"]
        for group, skill, updated, run_id in (
            ("", role, role["updated_at"], "run-role"),
            ("p", p, p["updated_at"], "run-p"),
            ("q", q, q_stored["updated_at"], "run-q"),
        ):
            (item,) = summary["enhanced"][group]
            assert (
                item["id"],
                item["version"],
                item["updated_at"],
                item["digest_run_id"],
            ) == (
                skill["id"],
                skill["version"],
                updated,
                run_id,
            )
        assert summary["last_digest_run_id"] == summary["digest_run_id"] == "run-q"
        assert summary["counts"]["enhanced"] == 3

    monkeypatch.setattr(store, "_timestamp", lambda: "2026-01-02T00:00:00Z")
    asyncio.run(run())


@pytest.mark.parametrize(
    "attribution",
    [
        {"updated_by": "digest:run"},
        {"history": [{"action": "enhanced"}]},
        {"history": [{"action": "updated", "actor": "digest-worker"}]},
    ],
)
def test_digest_attribution_marks_v1_enhanced(attribution):
    assert store.is_enhanced({"status": "active", "version": 1, **attribution})
    assert not store.is_enhanced({"status": "retired", "version": 1, **attribution})


def test_update_with_digest_run_marks_skill_enhanced(documents):
    async def run():
        skill = await store.add_skill("po", "Write", "Be clear")
        updated = await store.update_skill(
            "po", skill["id"], content="Digest body", digest_run_id=" digest-1 "
        )
        assert updated["version"] == 2
        assert updated["digest_run_id"] == "digest-1"
        assert store.is_enhanced(updated)
        summary = await store.get_agent_skill_summary("po", profile="vimalmenon")
        (item,) = summary["enhanced"][""]
        assert item["id"] == skill["id"]
        assert item["digest_run_id"] == summary["last_digest_run_id"] == "digest-1"
        assert summary["created"] == []

    asyncio.run(run())


def test_summary_inheritance_preserves_conflict_resolution_and_profile_isolation(
    documents,
):
    async def run():
        profile = "vimalmenon"
        await store.add_skill("po", "Profile role", "body", profile_id=profile)
        winner = await store.add_skill(
            "po",
            "Conflict",
            "body",
            scope="profile",
            profile_id=profile,
            digest_run_id="profile-run",
            actor="editor",
        )
        await store.add_skill("po", "Conflict", "other body")
        await store.add_skill("po", "Role", "body")
        await store.add_skill("po", "Shared", "body", scope="shared")
        for scope in ("profile", "profile_role"):
            await store.add_skill(
                "po", "Other profile", "body", scope=scope, profile_id="other"
            )

        summary = await store.get_agent_skill_summary("po", profile_id=profile)
        items = summary["inherited"]
        assert (
            [item["scope"] for item in items]
            == summary["precedence"]
            == [
                "profile_role",
                "profile",
                "role",
                "shared",
            ]
        )
        assert [item["source"] for item in items] == summary["precedence"]
        assert [item["source_scope_key"] for item in items] == [
            "po:profile:vimalmenon",
            "profile:vimalmenon",
            "po",
            "shared",
        ]
        assert all(item["scope_key"] == item["source_scope_key"] for item in items)
        assert [item["name"] for item in items] == [
            "Profile role",
            "Conflict",
            "Role",
            "Shared",
        ]
        assert items[1]["id"] == winner["id"]
        assert items[1]["source_agent"] == "editor"
        assert items[1]["digest_run_id"] == "profile-run"

    asyncio.run(run())


def test_summary_validates_agents_and_profiles(documents):
    async def run():
        with pytest.raises(store.AgentNotFoundError, match="unknown agent 'ghost'"):
            await store.get_agent_skill_summary("ghost", "vimalmenon")
        with pytest.raises(store.UnknownProfileError, match="unknown profile 'ghost'"):
            await store.get_agent_skill_summary("po", profile="ghost")
        with pytest.raises(ValueError, match="agent_id is required"):
            await store.get_agent_skill_summary(" ")
        with pytest.raises(ValueError, match="profile is required"):
            await store.get_agent_skill_summary("po", profile=" ")

        assert (await store.get_agent_skill_summary("po"))["counts"] == EMPTY_COUNTS
        documents[store.AGENT_SKILLS_APP, "profile:legacy"] = {"id": "profile:legacy"}
        assert (await store.get_agent_skill_summary("po", "LEGACY"))[
            "profile"
        ] == "legacy"
        store.scope_profiles.get_profile.return_value = {"name": "registered"}
        assert (await store.get_agent_skill_summary("po", "registered"))[
            "counts"
        ] == EMPTY_COUNTS

    asyncio.run(run())


def test_summary_falls_back_to_key_reads_and_recognizes_custom_agent(
    documents, monkeypatch
):
    async def run():
        skill = await store.add_skill("Custom", "Role", "body")
        await store.add_skill("Custom", "Shared", "body", scope="shared")
        await store.add_skill("Custom", "Profile", "body", profile_id="vimalmenon")
        summary = await store.get_agent_skill_summary("custom")
        assert skill["id"] in {item["id"] for item in summary["created"]}
        monkeypatch.setattr(store, "query_items", AsyncMock(return_value=[]))
        summary = await store.get_agent_skill_summary(" Custom ")
        assert summary["agent_id"] == "Custom"
        assert [item["id"] for item in summary["created"]] == [skill["id"]]
        assert summary["counts"] == {
            "created": 1,
            "enhanced": 0,
            "shared": 1,
            "inherited": 2,
        }

    asyncio.run(run())


def test_summary_kill_switch_disables_inherited_not_inventory(documents):
    async def run():
        await store.add_skill("po", "Role", "body")
        config = await store.set_skill_kill_switch("role:po")
        disabled = await store.get_agent_skill_summary("po", "vimalmenon")
        assert disabled["kill_switch"] == config
        assert disabled["kill_switch"]["roles"] == ["po"]
        assert disabled["disabled"] is disabled["kill_switch_disabled"] is True
        assert disabled["disabled_by"] == "role"
        assert disabled["inherited"] == []
        assert disabled["counts"] == {**EMPTY_COUNTS, "created": 1}

        await store.clear_skill_kill_switch("role:po")
        enabled = await store.get_agent_skill_summary("po", "vimalmenon")
        assert enabled["disabled"] is enabled["kill_switch_disabled"] is False
        assert enabled["disabled_by"] is None
        assert enabled["counts"]["inherited"] == 1
        override = await store.get_agent_skill_summary("po", kill_switch=True)
        assert override["disabled_by"] == "global"

    asyncio.run(run())


def test_summary_route(client, admin_headers, documents):
    asyncio.run(store.add_skill("po", "Role", "body", digest_run_id="run"))
    with patch(
        "src.main.get_agent_skill_summary", wraps=store.get_agent_skill_summary
    ) as summary:
        response = client.get(
            f"{SUMMARY_PATH}?profile=vimalmenon", headers=admin_headers
        )
    assert response.status_code == 200
    data = response.json()
    assert data["agent_id"] == "po"
    assert data["profile_id"] == data["profile"] == "vimalmenon"
    assert data["counts"] == {**EMPTY_COUNTS, "enhanced": 1, "inherited": 1}
    assert (
        data["enhanced"][""][0]["digest_run_id"] == data["last_digest_run_id"] == "run"
    )
    assert "content" not in data["enhanced"][""][0]
    assert data["inherited"][0]["content"] == "body"
    assert data["inherited"][0]["source_scope_key"] == "po"
    summary.assert_awaited_once_with("po", profile="vimalmenon")


@pytest.mark.parametrize(
    "error, status",
    [
        (store.AgentNotFoundError("unknown agent 'ghost'"), 404),
        (store.UnknownProfileError("unknown profile 'ghost'"), 404),
        (ValueError("profile is required"), 400),
        (UpstreamError("Clio unavailable"), 502),
    ],
)
def test_summary_route_maps_errors(client, admin_headers, error, status):
    with patch("src.main.get_agent_skill_summary", AsyncMock(side_effect=error)):
        response = client.get(SUMMARY_PATH, headers=admin_headers)
    assert response.status_code == status
    assert response.json()["detail"] == str(error)
