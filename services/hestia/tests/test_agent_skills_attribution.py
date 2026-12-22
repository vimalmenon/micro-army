import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

import agent_skills as store
from agent_skills_models import AgentSkill, AgentSkillUpdateRequest

SKILL = {
    "id": "skill-1",
    "agent_id": "po",
    "name": "Write",
    "content": "Be clear",
    "description": "",
    "version": 1,
    "status": "active",
    "retired_at": None,
    "scope": "role",
    "scope_id": "po",
    "profile_id": "",
    "digest": "",
    "digest_run_id": "",
    "created_at": "2026-01-01T00:00:00+00:00",
    "updated_at": "2026-01-01T00:00:00+00:00",
    "created_by": "po",
    "updated_by": "po",
    "history": [],
}


@pytest.fixture
def documents(monkeypatch):
    docs = {}

    async def get(app, key):
        return deepcopy(docs.get((app, key)))

    async def put(app, key, **fields):
        docs[app, key] = deepcopy(fields)

    async def query(app):
        return [
            deepcopy(fields)
            for (namespace, _), fields in docs.items()
            if app == namespace
        ]

    monkeypatch.setattr(store, "get_item", get)
    monkeypatch.setattr(store, "put_item", put)
    monkeypatch.setattr(store, "query_items", query)
    return docs


@pytest.mark.parametrize(
    "actor, expected", [(None, "po"), ("", "po"), ("editor", "editor")]
)
def test_add_attribution_defaults_and_explicit_actor(documents, actor, expected):
    skill = asyncio.run(store.add_skill("po", "Write", "Be clear", actor=actor))
    (persisted,) = asyncio.run(store.list_skills("po"))
    assert persisted == skill
    assert skill["created_by"] == skill["updated_by"] == expected
    assert skill["history"][0]["actor"] == expected
    assert not store.is_enhanced(skill)


def test_add_explicit_actor_persists_in_document(documents):
    asyncio.run(store.add_skill("po", "Write", "Be clear", actor="elara"))
    stored = documents[store.AGENT_SKILLS_APP, "po"]["skills"][0]
    assert stored["created_by"] == stored["updated_by"] == "elara"
    assert stored["history"][0]["actor"] == "elara"


def test_update_attribution_history_and_digest(documents, monkeypatch):
    async def run():
        skill = await store.add_skill(
            "po", "Write", "Be clear", actor="author", profile_id="p"
        )
        monkeypatch.setattr(store, "_timestamp", lambda: "2026-12-22T00:00:00Z")
        updated = await store.update_skill(
            "po",
            skill["id"],
            name=" Write ",
            content="Use bullets",
            actor="editor",
            profile_id="p",
        )
        assert updated["version"] == 2
        assert updated["created_by"] == "author"
        assert updated["updated_by"] == "editor"
        assert updated["digest"] == store.prompt_digest("Write\n2\nUse bullets")
        assert updated["history"][:-1] == skill["history"]
        assert updated["history"][-1] == {
            "action": "updated",
            "at": "2026-12-22T00:00:00Z",
            "actor": "editor",
            "version": 2,
            "from_version": 1,
            "to_version": 2,
            "scope": "profile_role",
            "scope_id": "p",
            "changed_fields": ["content"],
            "changes": {"content": {"from": "Be clear", "to": "Use bullets"}},
        }
        assert updated["updated_at"] == updated["history"][-1]["at"]
        assert await store.list_skills("po", profile_id="p") == [updated]
        assert store.is_enhanced(updated)

    asyncio.run(run())


def test_update_description_changes_and_actor_default(documents):
    async def run():
        skill = await store.add_skill("po", "Write", "Be clear", actor="author")
        updated = await store.update_skill(
            "po", skill["id"], description="Adds clarity", content="New content"
        )
        assert updated["version"] == 2
        assert updated["created_by"] == "author"
        assert updated["updated_by"] == "po"
        assert updated["description"] == "Adds clarity"
        event = updated["history"][-1]
        assert event["action"] == "updated"
        assert event["actor"] == "po"
        assert event["changed_fields"] == ["content", "description"]
        assert event["changes"]["description"] == {
            "from": "",
            "to": "Adds clarity",
        }
        assert (await store.list_skills("po"))[0] == updated

    asyncio.run(run())


def test_retire_keeps_retired_and_excluded_from_enhanced_persistently(documents):
    async def run():
        skill = await store.add_skill("po", "Write", "Be clear", actor="author")
        retired = await store.retire_skill("po", skill["id"], actor="reviewer")
        assert retired["status"] == "retired"
        assert retired["version"] == 2
        assert retired["updated_by"] == retired["history"][-1]["actor"] == "reviewer"
        assert retired["created_by"] == "author"
        assert retired["history"][-1]["action"] == "retired"
        assert retired["history"][-1]["from_status"] == "active"
        assert retired["history"][-1]["to_status"] == "retired"
        assert not store.is_enhanced(retired)

        stored = (await store.list_skills("po", status="retired"))[0]
        assert stored["status"] == "retired"
        assert stored["version"] == 2
        assert not store.is_enhanced(stored)
        assert await store.retire_skill("po", skill["id"], actor="other") == stored
        assert (await store.list_skills("po")) == []

        revised = await store.update_skill(
            "po", skill["id"], description="Archived", actor="editor"
        )
        assert revised["version"] == 3
        assert revised["status"] == "retired"
        assert revised["retired_at"] == retired["retired_at"]
        assert revised["created_by"] == "author"
        assert revised["updated_by"] == revised["history"][-1]["actor"] == "editor"
        assert not store.is_enhanced(revised)

    asyncio.run(run())


@pytest.mark.parametrize(
    "fields",
    [{}, {"actor": "editor"}, {"name": " "}, {"content": ""}],
)
def test_update_validation(fields):
    with pytest.raises(ValueError, match="required"):
        asyncio.run(store.update_skill("po", "missing", **fields))


def test_update_missing_skill(documents):
    with pytest.raises(store.SkillNotFoundError, match="missing"):
        asyncio.run(store.update_skill("po", "missing", name="Write"))
    assert not documents


def test_legacy_attribution_and_history_actor_backfill_without_rewrite(documents):
    legacy = {
        "id": "old",
        "name": "Write",
        "text": "Be clear",
        "history": [
            {"action": "created"},
            {"action": "updated", "actor": "known"},
        ],
    }
    documents[store.AGENT_SKILLS_APP, "po"] = {"skills": [legacy]}
    (skill,) = asyncio.run(store.list_skills("po"))
    assert skill["created_by"] == skill["updated_by"] == "po"
    assert [event["actor"] for event in skill["history"]] == ["po", "known"]
    assert "created_by" not in legacy and "actor" not in legacy["history"][0]
    assert documents[store.AGENT_SKILLS_APP, "po"] == {"skills": [legacy]}

    legacy_missing_history = {
        "id": "old2",
        "name": "Older",
        "text": "Use lists",
        "created_at": "2026-01-01T00:00:00Z",
    }
    documents[store.AGENT_SKILLS_APP, "po"]["skills"].append(legacy_missing_history)
    older = next(
        item for item in asyncio.run(store.list_skills("po")) if item["id"] == "old2"
    )
    assert older["created_by"] == older["updated_by"] == "po"
    assert older["history"][0]["action"] == "created"
    assert older["history"][0]["actor"] == "po"
    assert "created_by" not in legacy_missing_history

    model = AgentSkill(id="old", agent_id="po", name="Write", content="Be clear")
    assert model.created_by == model.updated_by == "po"
    explicit = AgentSkill(
        id="old",
        agent_id="po",
        name="Write",
        content="Be clear",
        created_by="author",
        updated_by="editor",
    )
    assert (explicit.created_by, explicit.updated_by) == ("author", "editor")
    assert store.normalize_scope("po", "role") == ("role", "po")


def test_patch_route_forwards_fields_and_requires_admin(
    client, admin_headers, monkeypatch
):
    updated = {**SKILL, "version": 2, "name": "Write briefly", "updated_by": "editor"}
    update = AsyncMock(return_value=updated)
    monkeypatch.setattr("src.main.update_agent_skill", update)
    path = "/api/v1/agent-skills/po/skill-1"
    body = {"name": "Write briefly", "description": "", "actor": "editor"}
    params = {"scope": "profile_role", "scope_id": "p", "profile_id": "p"}
    assert client.patch(path, json=body).status_code in (401, 403)
    response = client.patch(path, json=body, params=params, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == updated
    update.assert_awaited_once_with(
        "po",
        "skill-1",
        name="Write briefly",
        content=None,
        description="",
        actor="editor",
        profile_id="p",
        scope="profile_role",
        scope_id="p",
    )
    missing = AsyncMock(side_effect=store.SkillNotFoundError("skill missing not found"))
    monkeypatch.setattr("src.main.update_agent_skill", missing)
    assert (
        client.patch(
            path, json={"content": "New content"}, headers=admin_headers
        ).status_code
        == 404
    )
    bad = AsyncMock(side_effect=ValueError("skill content is required"))
    monkeypatch.setattr("src.main.update_agent_skill", bad)
    assert (
        client.patch(path, json={"content": ""}, headers=admin_headers).status_code
        == 400
    )


def test_add_route_forwards_actor_and_model_request_validation(
    client, admin_headers, monkeypatch
):
    created = {**SKILL, "created_by": "elara", "updated_by": "elara"}
    add = AsyncMock(return_value=created)
    monkeypatch.setattr("src.main.add_agent_skill", add)
    response = client.post(
        "/api/v1/agent-skills/po",
        headers=admin_headers,
        json={"name": "Write", "content": "Be clear", "actor": "elara"},
    )
    assert response.status_code == 200
    assert response.json()["created_by"] == "elara"
    assert add.await_args.kwargs["actor"] == "elara"

    request = AgentSkillUpdateRequest(name=" Rename ", actor="editor")
    assert request.model_dump() == {
        "name": " Rename ",
        "content": None,
        "description": None,
        "actor": "editor",
    }
    # Request model itself is permissive; the store enforces non-empty strings.
    blank = AgentSkillUpdateRequest(name="   ")
    assert blank.name == "   "
    assert deepcopy(created) == created
