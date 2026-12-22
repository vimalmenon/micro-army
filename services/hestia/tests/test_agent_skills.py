import asyncio
from copy import deepcopy
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest

import agent_skills as store
import daily_digest
import skill_resolver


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


def test_versioned_skill_round_trip(documents):
    async def run():
        skill = await store.add_skill(
            " po ", " Write clearly ", " Use bullets ", version=2
        )
        assert skill["name"] == "Write clearly"
        assert skill["digest"] == store.prompt_digest("Write clearly\n2\nUse bullets")
        assert len(skill["id"]) == 12
        assert await store.list_skills("po") == [skill]

        retired = await store.retire_skill("po", skill["id"])
        assert retired["version"] == 3
        assert retired["digest"] != skill["digest"]
        assert retired["retired_at"] == retired["updated_at"]
        assert retired["history"] == [
            {
                "version": 2,
                "action": "created",
                "at": skill["created_at"],
                "scope": "role",
                "scope_id": "po",
                "actor": "po",
            },
            {
                "version": 3,
                "action": "retired",
                "at": retired["retired_at"],
                "scope": "role",
                "scope_id": "po",
                "actor": "po",
                "from_version": 2,
                "to_version": 3,
                "from_status": "active",
                "to_status": "retired",
            },
        ]
        assert await store.retire_skill("po", skill["id"]) == retired
        assert await store.list_skills("po") == []
        assert await store.list_skills("po", "retired") == [retired]
        assert await store.list_skills("po", include_retired=True) == [retired]
        with pytest.raises(store.SkillNotFoundError, match="missing"):
            await store.retire_skill("po", "missing")

    asyncio.run(run())


@pytest.mark.parametrize(
    "args, kwargs, message",
    [
        (("", "name", "content"), {}, "agent_id"),
        (("po", "", "content"), {}, "name"),
        (("po", "name", ""), {}, "content"),
        (("po", "name", "content"), {"version": True}, "version"),
        (("po", "name", "content"), {"scope": "role", "profile_id": "p"}, "only valid"),
        (
            ("po", "name", "content"),
            {"scope": "role", "scope_id": "other"},
            "must match",
        ),
        (("po", "name", "content"), {"scope": "shared", "scope_id": "p"}, "must not"),
        (("po", "name", "content"), {"scope": "profile"}, "required"),
        (
            ("po", "name", "content"),
            {"scope": "profile+role", "profile_id": "p", "scope_id": "q"},
            "must match",
        ),
        (("po", "name", "content"), {"scope": "invalid"}, "invalid skill scope"),
    ],
)
def test_add_validation(documents, args, kwargs, message):
    with pytest.raises(ValueError, match=message):
        asyncio.run(store.add_skill(*args, **kwargs))
    assert not documents


def test_precedence_deduplication_and_profile_isolation(documents):
    async def run():
        targets = [
            ("profile+role", "active-profile"),
            ("role", ""),
            ("profile", "active-profile"),
            ("shared", ""),
        ]
        for scope, profile in targets:
            await store.add_skill(
                "po", f"Unique {scope}", scope, scope=scope, profile_id=profile
            )
            await store.add_skill(
                "po",
                "Conflict skill" if profile else "CONFLICT Skill",
                scope,
                scope=scope,
                profile_id=profile,
            )
        for scope in ("profile_role", "profile"):
            await store.add_skill(
                "po", "Other profile", scope, scope=scope, profile_id="other"
            )
        retired = await store.add_skill("po", "Retired", "must not appear")
        await store.retire_skill("po", retired["id"])
        documents[store.AGENT_SKILLS_APP, "po"]["skills"].append(
            {
                "id": "misfiled",
                "name": "Misfiled",
                "text": "must not appear",
                "profile_id": "other",
            }
        )

        result = await skill_resolver.resolve_skills(
            "po", " active-profile ", digest_run_id="run"
        )
        assert [group["scope"] for group in result["groups"]] == list(store.SCOPES)
        assert (
            result["items"]
            == result["skills"]
            == [item for group in result["groups"] for item in group["items"]]
        )
        assert [skill["content"] for skill in result["skills"]] == [
            "profile+role",
            "profile+role",
            "role",
            "profile",
            "shared",
        ]
        conflicts = [
            skill
            for skill in result["skills"]
            if skill["name"].casefold() == "conflict skill"
        ]
        assert len(conflicts) == 1 and conflicts[0]["scope"] == "profile_role"
        assert all(
            skill["digest_run_id"] == "run"
            and skill["digest"] == store.skill_digest(skill)
            for skill in result["skills"]
        )
        assert len(await store.list_skills("po", profile_id="active-profile")) == 8

    asyncio.run(run())


def test_caps_and_supplied_scopes():
    def resolve(**kwargs):
        return asyncio.run(
            store.resolve_skills(
                "po",
                "profile-x",
                kill_switch=False,
                supplied_scopes={
                    "po:profile:profile-x": [
                        {"id": "a", "name": "A", "text": "a", "version": Decimal(3)}
                    ],
                    "role": [
                        {"id": str(i), "name": f"Role {i}", "text": "x" * 15}
                        for i in range(4)
                    ],
                    "profile": [
                        {"id": "a", "name": "Duplicate ID", "content": "duplicate"}
                    ],
                    "shared": [{"id": "s", "name": "Shared", "content": "y" * 900}],
                },
                **kwargs,
            )
        )

    result = resolve(max_per_scope=2)
    assert [len(group["items"]) for group in result["groups"]] == [1, 2, 0, 1]
    assert result["skills"][0]["version"] == 3
    assert len(result["skills"][-1]["content"]) == store.DEFAULT_MAX_SKILL_CHARS
    assert result["skills"][-1]["content"].endswith("...")
    assert result["skills"][-1]["digest"] == store.skill_digest(result["skills"][-1])

    chars = resolve(max_chars_per_scope=20)
    assert [len(group["items"]) for group in chars["groups"]] == [1, 1, 0, 0]
    budget = len(store.format_skills_block(result["skills"][:1]))
    total = resolve(max_total_chars=budget)
    assert total["skills"] == result["skills"][:1]
    assert len(total["prompt_block"]) == budget
    assert resolve(max_total_chars=1)["prompt_block"] == ""
    with pytest.raises(ValueError, match="max_per_scope"):
        resolve(max_per_scope=False)


def test_global_and_scoped_kill_switches(documents):
    async def run():
        await store.add_skill("po", "PO", "role")
        await store.add_skill("oracle", "Oracle", "role")
        await store.set_skill_kill_switch("global", reason="maintenance")
        config = documents[store.SKILL_SETTINGS_APP, "kill-switch"]
        assert config["global"] is True and config["reason"] == "maintenance"
        assert (await store.get_skill_kill_switch())["disabled"] is True
        off = await store.resolve_skills("po", "p")
        assert off["disabled"] and off["disabled_by"] == "global"
        assert not off["skills"] and not any(group["items"] for group in off["groups"])
        assert not (await store.clear_skill_kill_switch("global"))["disabled"]

        await store.set_kill_switch("role:po")
        assert (await store.resolve_skills("po"))["disabled_by"] == "role"
        assert await store.skills_for_agent("oracle")
        await store.clear_skill_kill_switch("role", agent_id="po")
        await store.set_skill_kill_switch("profile", profile_id="p")
        assert (await store.resolve_skills("po", "p"))["disabled_by"] == "profile"
        assert await store.skills_for_agent("po", "q")
        await store.clear_skill_kill_switch("profile:p")
        await store.set_skill_kill_switch("profile+role", agent_id="po", profile_id="p")
        assert (await store.resolve_skills("po", "p"))["disabled_by"] == "profile_role"
        assert await store.skills_for_agent("oracle", "p")
        assert (await store.resolve_skills("po", kill_switch=True))[
            "disabled_by"
        ] == "global"
        assert (await store.resolve_skills("po", "p", kill_switch={"profiles": ["p"]}))[
            "disabled_by"
        ] == "profile"
        assert store.kill_switch_disabled({"role:po": True}, "po") == (True, "role")
        documents[store.SKILL_SETTINGS_APP, "kill-switch"]["scopes"] = {"role:po": True}
        await store.clear_skill_kill_switch("role:po")
        assert await store.skills_for_agent("po", "q")

    asyncio.run(run())


def test_effective_prompt_snapshot(documents):
    async def run():
        skill = await store.add_skill(
            "po", "Summary", "Use bullets", profile_id="p", version=4
        )
        result = await store.build_effective_prompt(
            "po",
            "BASE ",
            profile_id="p",
            digest_run_id="run-123",
            now="2026-12-22T00:00:00Z",
        )
        prompt, snapshot = result["prompt"], result["snapshot"]
        assert prompt.startswith(f"BASE \n\n{store.SKILLS_HEADING}\n")
        assert (
            f"[Summary v4 scope=profile_role digest={skill['digest'][:12]}] Use bullets"
            in prompt
        )
        assert snapshot["effective_prompt"] == snapshot["prompt"] == prompt
        assert snapshot["prompt_sha256"] == store.prompt_digest(prompt)
        assert snapshot["recorded_at"] == "2026-12-22T00:00:00Z"
        assert snapshot["skill_ids"] == [skill["id"]]
        assert snapshot["skill_digests"] == [skill["digest"]]
        assert snapshot["skills"][0]["version"] == 4
        assert (
            snapshot["skills"][0]["digest_run_id"]
            == snapshot["digest_run_id"]
            == "run-123"
        )
        assert await store.get_effective_prompt_snapshot(snapshot["id"]) == snapshot
        assert await store.list_effective_prompt_snapshots(
            agent_id="po", digest_run_id="run-123"
        ) == [snapshot]
        assert await store.list_effective_prompt_snapshots(agent_id="oracle") == []
        assert await store.inject_agent_skills("po", "BASE ", profile_id="p") == prompt
        assert await store.inject_skills("po", "BASE ", kill_switch=True) == "BASE "
        snapshots = await store.list_effective_prompt_snapshots(agent_id="po")
        assert len(snapshots) == 3
        assert all(entry["digest_run_id"] for entry in snapshots)
        assert sum(not entry["skills"] for entry in snapshots) == 1
        await store.inject_skills("po", "BASE ", record_snapshot=False)
        assert await store.list_effective_prompt_snapshots(agent_id="po") == snapshots

    asyncio.run(run())


def test_reads_fail_soft_for_prompts_but_not_mutations(documents, monkeypatch):
    async def run():
        read = AsyncMock(side_effect=store.UpstreamError("Clio offline"))
        put = AsyncMock()
        monkeypatch.setattr(store, "get_item", read)
        monkeypatch.setattr(store, "put_item", put)
        assert await store.inject_skills("po", "BASE", record_snapshot=False) == "BASE"
        with pytest.raises(store.UpstreamError):
            await store.add_skill("po", "name", "content")
        with pytest.raises(store.UpstreamError):
            await store.set_skill_kill_switch("global")
        put.assert_not_awaited()

    asyncio.run(run())


def test_snapshot_failure_preserves_augmented_prompt(documents, monkeypatch):
    async def run():
        await store.add_skill("po", "Summary", "Use bullets")
        monkeypatch.setattr(
            store, "put_item", AsyncMock(side_effect=httpx.ConnectError("offline"))
        )
        assert "Use bullets" in await store.inject_skills("po", "BASE")

    asyncio.run(run())


def test_daily_digest_sends_the_snapshotted_system_prompt(documents, monkeypatch):
    async def run():
        await store.add_skill(
            daily_digest.DIGEST_AGENT_ID, "Operations", "Lead with outages"
        )
        monkeypatch.setattr(
            daily_digest, "inject_lessons", AsyncMock(return_value="BASE\n\nLessons")
        )
        generate = AsyncMock(return_value="generated digest")
        monkeypatch.setattr(daily_digest, "generate_text", generate)
        assert await daily_digest.generate_digest([]) == "generated digest"
        system = generate.call_args.args[1]
        assert system.startswith("BASE\n\nLessons\n\nSkills")
        assert "Lead with outages" in system
        (snapshot,) = await store.list_effective_prompt_snapshots(
            agent_id=daily_digest.DIGEST_AGENT_ID
        )
        assert snapshot["effective_prompt"] == system and snapshot["digest_run_id"]

    asyncio.run(run())
