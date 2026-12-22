"""COM-10231: profile-scoped UX lessons (outcome -> digest -> prompt injection)."""

import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import agent_lessons as store
import agent_lessons_digest as digest
import agent_outcomes
import design_suggest
import po_status
import pytest
import ux_story_generator
from agent_lessons import AGENT_LESSONS_APP
from agent_lessons_digest import LESSON_SETS_APP
from athena_client import UpstreamError


@pytest.fixture
def docs(monkeypatch):
    items = {}

    async def get_item(app, key):
        return deepcopy(items.get((app, key)))

    async def put_item(app, key, **fields):
        items[(app, key)] = deepcopy({"app": app, "id": key, **fields})

    monkeypatch.setattr(store, "get_item", get_item)
    monkeypatch.setattr(store, "put_item", put_item)
    monkeypatch.setattr(digest, "get_item", get_item)
    monkeypatch.setattr(digest, "put_item", put_item)
    return items


def _outcome(
    outcome_id,
    *,
    profile="",
    source="s1",
    signal="accepted",
    evidence="Improve contrast",
    details=None,
    agent_id="ux-designer",
):
    return SimpleNamespace(
        id=outcome_id,
        agent_id=agent_id,
        source=source,
        signal=signal,
        story_id=None,
        timestamp="2026-12-22T10:00:00+00:00",
        evidence=evidence,
        details=details if details is not None else {},
        profile=profile or None,
    )


def _model_lessons(entries):
    return AsyncMock(return_value=json.dumps(entries))


def test_accepted_and_dismissed_ux_outcomes_carry_profile(monkeypatch):
    stored = {}
    writes = []

    async def get_item(app, key):
        return deepcopy(stored.get((app, key)))

    async def put_item(app, key, **fields):
        stored[(app, key)] = deepcopy({"app": app, "id": key, **fields})
        writes.append((app, key, fields))

    monkeypatch.setattr(agent_outcomes, "get_item_strict", get_item)
    monkeypatch.setattr(agent_outcomes, "put_item", put_item)
    shared = asyncio.run(
        agent_outcomes.record_outcome(
            "ux-designer",
            "s-home",
            "accepted",
            timestamp="2026-12-22T10:00:00+00:00",
            evidence="Improve contrast",
            details={"origin": "admin-feedback"},
            profile="vimalmenon",
        )
    )
    assert shared["profile"] == "vimalmenon"
    assert shared["details"]["profile"] == "vimalmenon"
    assert stored[("agent-outcomes", shared["id"])]["profile"] == "vimalmenon"

    # accept/dismiss pass the suggestion profile through record_feedback_outcome.
    items = {
        "accept": {"id": "accept", "title": "Speed up", "profile": "admin"},
        "dismiss": {"id": "dismiss", "title": "Retype", "profile": "completeautomate"},
    }
    monkeypatch.setattr(
        po_status, "get_item", AsyncMock(side_effect=lambda app, key: items.get(key))
    )
    monkeypatch.setattr(po_status, "put_item", AsyncMock())
    record = AsyncMock(return_value={"id": "x"})
    monkeypatch.setattr(po_status, "record_outcome", record)
    monkeypatch.setattr(
        "po.create_story", AsyncMock(return_value={"identifier": "COM-1"})
    )
    asyncio.run(po_status.accept_ux_suggestion("accept"))
    asyncio.run(po_status.dismiss_ux_suggestion("dismiss", reason="Too broad"))
    profiles = [call.kwargs["profile"] for call in record.await_args_list]
    assert profiles == ["admin", "completeautomate"]


def test_profile_digest_turns_ux_outcomes_into_profile_lessons(docs, monkeypatch):
    outcomes = [
        _outcome(
            "o-admin",
            profile="admin",
            source="sug-admin",
            evidence="Accepted: clarify spacing",
            details={"origin": "admin-feedback", "profile": "admin"},
        ),
        _outcome(
            "o-complete",
            profile="completeautomate",
            source="sug-complete",
            signal="rejected",
            evidence="Dismissed: too broad",
            details={"origin": "admin-feedback", "profile": "completeautomate"},
        ),
    ]
    monkeypatch.setattr(digest, "list_outcomes", AsyncMock(return_value=outcomes))
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons(
            [
                {
                    "text": "Use compact spacing blocks",
                    "source_outcome_id": "o-admin",
                    "evidence": "Accepted: clarify spacing",
                }
            ]
        ),
    )

    result = asyncio.run(
        digest.digest_lessons_for_agent(
            "ux-designer", max_lessons=2, profile_id="admin"
        )
    )

    assert result["changed"] is True
    assert result["profile_id"] == "admin"
    lessons_doc = docs[(AGENT_LESSONS_APP, "profile:admin")]
    assert lessons_doc["agent_id"] == "profile:admin"
    [lesson] = lessons_doc["lessons"]
    assert lesson["agent_id"] == "ux-designer"
    assert lesson["scope"] == "profile"
    assert lesson["scope_id"] == "admin"
    assert lesson["profile_id"] == "admin"
    assert lesson["source_outcome_id"] == "o-admin"
    assert lesson["provenance"]["suggestion_id"] == "sug-admin"
    assert lesson["provenance"]["profile_id"] == "admin"
    assert lesson["provenance"]["outcome_ids"] == ["o-admin"]
    assert lesson["history"][0]["scope"] == "profile"
    assert lesson["history"][0]["scope_id"] == "admin"

    sets = asyncio.run(digest.list_lesson_sets("ux-designer", profile_id="admin"))
    assert sets["profile_id"] == "admin"
    assert sets["current_version"] == 1
    assert sets["versions"][0]["outcome_ids"] == ["o-admin"]


def test_digest_groups_ux_outcomes_by_profile_and_isolates_cross_profile(
    docs, monkeypatch
):
    outcomes = [
        _outcome("o-a", profile="admin", source="s-a", evidence="admin issue"),
        _outcome(
            "o-b",
            profile="completeautomate",
            source="s-b",
            signal="rejected",
            evidence="marketing issue",
            details={"origin": "admin-feedback"},
        ),
    ]
    prompts = []

    async def generate(prompt, system=""):
        prompts.append(prompt)
        outcome_id = "o-a" if '"outcome_id": "o-a"' in prompt else "o-b"
        return json.dumps(
            [
                {
                    "text": f"Lesson from {outcome_id}",
                    "source_outcome_id": outcome_id,
                }
            ]
        )

    monkeypatch.setattr(digest, "list_outcomes", AsyncMock(return_value=outcomes))
    monkeypatch.setattr(digest, "generate_text", generate)

    result = asyncio.run(digest.digest_lessons_for_agent("ux-designer"))

    assert set(result["profiles"]) == {"admin", "completeautomate"}
    assert result["role"] is None
    assert result["changed"] is True
    assert len(prompts) == 2
    assert all(("o-a" in p) != ("o-b" in p) for p in prompts)
    admin = docs[(AGENT_LESSONS_APP, "profile:admin")]["lessons"]
    complete = docs[(AGENT_LESSONS_APP, "profile:completeautomate")]["lessons"]
    assert [lesson["text"] for lesson in admin] == ["Lesson from o-a"]
    assert [lesson["text"] for lesson in complete] == ["Lesson from o-b"]
    assert admin[0]["scope_id"] == "admin"
    assert complete[0]["scope_id"] == "completeautomate"


def test_profile_digest_dedupes_and_bounds_and_rolls_back(docs, monkeypatch):
    existing = asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Reuse the existing tokens",
            scope="profile",
            profile_id="admin",
            evidence="prior",
        )
    )
    outcomes = [_outcome("o1", profile="admin", source="s1")]
    monkeypatch.setattr(digest, "list_outcomes", AsyncMock(return_value=outcomes))
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons(
            [
                {
                    "text": "Reuse the existing tokens",
                    "source_outcome_id": "o1",
                },
                {"text": "New lesson one", "source_outcome_id": "o1"},
                {"text": "New lesson two", "source_outcome_id": "o1"},
            ]
        ),
    )
    first = asyncio.run(
        digest.digest_lessons_for_agent(
            "ux-designer", max_lessons=1, profile_id="admin"
        )
    )
    assert first["changed"] is True
    assert len(first["added"]) == 1
    assert first["skipped_duplicates"] == ["Reuse the existing tokens"]
    assert first["skipped_cap"] == 1
    assert len(docs[(AGENT_LESSONS_APP, "profile:admin")]["lessons"]) == 2

    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons([{"text": "Third lesson", "source_outcome_id": "o1"}]),
    )
    second = asyncio.run(
        digest.digest_lessons_for_agent(
            "ux-designer", max_lessons=1, profile_id="admin"
        )
    )
    assert second["version"] == 2
    assert [
        l["text"] for l in docs[(AGENT_LESSONS_APP, "profile:admin")]["lessons"]
    ] == [
        existing["text"],
        "New lesson one",
        "Third lesson",
    ]

    rolled = asyncio.run(digest.rollback_lessons("ux-designer", profile_id="admin"))
    assert rolled["changed"] is True
    assert rolled["profile_id"] == "admin"
    assert [
        l["text"] for l in docs[(AGENT_LESSONS_APP, "profile:admin")]["lessons"]
    ] == ["Reuse the existing tokens", "New lesson one"]


def test_precedence_and_cross_profile_exclusion(docs):
    admin = asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Admin profile lesson",
            scope="profile",
            profile_id="admin",
            evidence="a",
        )
    )
    complete = asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Complete profile lesson",
            scope="profile",
            profile_id="completeautomate",
            evidence="b",
        )
    )
    role = asyncio.run(
        store.add_lesson("ux-designer", "UX role lesson", scope="role", evidence="c")
    )
    shared = asyncio.run(
        store.add_lesson("ux-designer", "Shared lesson", scope="shared", evidence="d")
    )

    selected = asyncio.run(store.lessons_for_agent("ux-designer", profile_id="admin"))
    assert [lesson["text"] for lesson in selected] == [
        "Admin profile lesson",
        "UX role lesson",
        "Shared lesson",
    ]
    prompt = asyncio.run(
        store.inject_lessons("ux-designer", "BASE", profile_id="admin", max_per_scope=5)
    )
    assert "Admin profile lesson" in prompt
    assert "Complete profile lesson" not in prompt
    assert "UX role lesson" in prompt and "Shared lesson" in prompt
    other = asyncio.run(
        store.lessons_for_agent("ux-designer", profile_id="completeautomate")
    )
    assert [lesson["id"] for lesson in other] == [
        complete["id"],
        role["id"],
        shared["id"],
    ]
    assert admin["id"] not in [lesson["id"] for lesson in other]

    # Cross-profile lesson is only visible to another profile after approved promotion.
    with pytest.raises(store.ApprovalRequiredError):
        asyncio.run(
            store.promote_lesson(
                "ux-designer", complete["id"], profile_id="completeautomate"
            )
        )
    promoted = asyncio.run(
        store.promote_lesson(
            "ux-designer",
            complete["id"],
            profile_id="completeautomate",
            approved_by="Vimal",
        )
    )
    assert promoted["scope"] == "shared"
    admin_after = asyncio.run(
        store.lessons_for_agent("ux-designer", profile_id="admin", max_per_scope=5)
    )
    assert "Complete profile lesson" in [lesson["text"] for lesson in admin_after]


def test_per_scope_cap_enforced_for_ux_prompt(docs):
    for index in range(8):
        asyncio.run(
            store.add_lesson(
                "ux-designer",
                f"Profile lesson {index}",
                scope="profile",
                profile_id="admin",
                evidence="p",
            )
        )
        asyncio.run(
            store.add_lesson(
                "ux-designer", f"Role lesson {index}", scope="role", evidence="r"
            )
        )
        asyncio.run(
            store.add_lesson(
                "ux-designer", f"Shared lesson {index}", scope="shared", evidence="s"
            )
        )

    selected = asyncio.run(store.lessons_for_agent("ux-designer", profile_id="admin"))
    counts = {}
    for lesson in selected:
        counts[lesson["scope"]] = counts.get(lesson["scope"], 0) + 1
    assert counts == {
        "profile": store.UX_MAX_LESSONS_PER_SCOPE,
        "role": store.UX_MAX_LESSONS_PER_SCOPE,
        "shared": store.UX_MAX_LESSONS_PER_SCOPE,
    }
    capped = asyncio.run(
        store.lessons_for_agent("ux-designer", profile_id="admin", max_per_scope=2)
    )
    assert len(capped) == 6
    prompt = asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )
    assert prompt.count("Profile lesson ") == store.UX_MAX_LESSONS_PER_SCOPE
    assert prompt.count("Role lesson ") == store.UX_MAX_LESSONS_PER_SCOPE
    assert prompt.count("Shared lesson ") == store.UX_MAX_LESSONS_PER_SCOPE
    assert "BASE" in prompt
    assert (
        asyncio.run(
            store.lessons_for_agent("ux-designer", profile_id="admin", max_per_scope=0)
        )
        == []
    )
    with pytest.raises(ValueError, match="max_per_scope"):
        asyncio.run(store.lessons_for_agent("ux-designer", max_per_scope=True))


def test_kill_switch_per_scope_and_clear(docs):
    for profile, text in (
        ("admin", "Admin lesson"),
        ("completeautomate", "Complete lesson"),
    ):
        asyncio.run(
            store.add_lesson(
                "ux-designer",
                text,
                scope="profile",
                profile_id=profile,
                evidence="p",
            )
        )
    asyncio.run(
        store.add_lesson("ux-designer", "Role lesson", scope="role", evidence="r")
    )
    asyncio.run(
        store.add_lesson("ux-designer", "Shared lesson", scope="shared", evidence="s")
    )

    assert (asyncio.run(store.get_lesson_kill_switch()))["disabled"] is False
    config = asyncio.run(
        store.set_lesson_kill_switch(
            "profile", profile_id="admin", reason="maintenance"
        )
    )
    assert config["disabled"] is True
    assert config["profiles"] == ["admin"]
    assert config["scopes"]["profile:admin"] is True
    assert config["reason"] == "maintenance"
    assert asyncio.run(store.get_lesson_kill_switch())["profiles"] == ["admin"]

    admin_prompt = asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )
    assert "Admin lesson" not in admin_prompt
    assert "Role lesson" in admin_prompt and "Shared lesson" in admin_prompt
    complete_prompt = asyncio.run(
        store.inject_active_lessons(
            "ux-designer", "BASE", profile_id="completeautomate"
        )
    )
    assert "Complete lesson" in complete_prompt

    asyncio.run(store.clear_lesson_kill_switch("profile:admin"))
    assert (asyncio.run(store.get_lesson_kill_switch()))["disabled"] is False
    assert "Admin lesson" in asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )

    asyncio.run(store.set_lesson_kill_switch("role", agent_id="ux-designer"))
    role_prompt = asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )
    assert "Role lesson" not in role_prompt
    assert "Admin lesson" in role_prompt and "Shared lesson" in role_prompt

    asyncio.run(store.clear_lesson_kill_switch("role:ux-designer"))
    asyncio.run(store.set_lesson_kill_switch("shared"))
    shared_prompt = asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )
    assert "Shared lesson" not in shared_prompt

    asyncio.run(store.set_lesson_kill_switch("global"))
    assert (
        asyncio.run(
            store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
        )
        == "BASE"
    )
    asyncio.run(store.clear_lesson_kill_switch("global"))
    assert "Admin lesson" in asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )


def test_kill_switch_accepts_legacy_scope_document(docs):
    docs[(store.LESSON_SETTINGS_APP, store.LESSON_KILL_SWITCH_ID)] = {
        "global": False,
        "roles": ["ux-designer"],
        "profiles": ["admin"],
        "scopes": {},
        "shared": True,
        "reason": "legacy",
    }
    asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Admin lesson",
            scope="profile",
            profile_id="admin",
            evidence="p",
        )
    )
    asyncio.run(
        store.add_lesson("ux-designer", "Role lesson", scope="role", evidence="r")
    )
    prompt = asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )
    assert "Admin lesson" not in prompt and "Role lesson" not in prompt


def test_kill_switch_read_failure_does_not_break_injection(docs, monkeypatch):
    asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Admin lesson",
            scope="profile",
            profile_id="admin",
            evidence="p",
        )
    )
    real_get = store.get_item

    async def flaky_get(app, key):
        if app == store.LESSON_SETTINGS_APP:
            raise UpstreamError("settings down")
        return await real_get(app, key)

    monkeypatch.setattr(store, "get_item", flaky_get)
    prompt = asyncio.run(
        store.inject_active_lessons("ux-designer", "BASE", profile_id="admin")
    )
    assert "Admin lesson" in prompt


def test_design_suggest_prompt_uses_profile_lessons_only(docs, monkeypatch):
    asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Complete-only UX hint",
            scope="profile",
            profile_id="completeautomate",
            evidence="p",
        )
    )
    for index in range(7):
        asyncio.run(
            store.add_lesson(
                "ux-designer",
                f"Admin extra {index}",
                scope="profile",
                profile_id="admin",
                evidence="p",
            )
        )
    asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Admin-only UX hint",
            scope="profile",
            profile_id="admin",
            evidence="p",
        )
    )
    asyncio.run(
        store.add_lesson("ux-designer", "Role UX hint", scope="role", evidence="r")
    )
    asyncio.run(
        store.add_lesson("ux-designer", "Shared UX hint", scope="shared", evidence="s")
    )
    captured = []

    import httpx

    screenshot = {
        "id": "shot-1",
        "url": "http://a/bytes",
        "profile": "admin",
        "website": "admin",
        "scene": "s",
        "viewport": "desktop",
    }
    with (
        patch(
            "design_suggest.get_article",
            new=AsyncMock(return_value={"content": "Design standards"}),
        ),
        patch("design_suggest.get_screenshot", new=AsyncMock(return_value=screenshot)),
        patch("design_suggest.httpx.AsyncClient") as client,
        patch(
            "design_suggest.analyze_image",
            new=AsyncMock(
                side_effect=lambda data, prompt: captured.append(prompt) or "[]"
            ),
        ),
        patch("issue_client.get_backlog", new=AsyncMock(return_value=[])),
        patch("po_status._scan_app", new=AsyncMock(return_value=[])),
        patch("po_status.put_item", new=AsyncMock()),
    ):
        client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=httpx.Response(
                200,
                content=b"image",
                request=httpx.Request("GET", screenshot["url"]),
            )
        )
        asyncio.run(design_suggest.generate_suggestions("shot-1"))

    [prompt] = captured
    assert "Admin-only UX hint" in prompt
    assert "Complete-only UX hint" not in prompt
    assert "Role UX hint" in prompt and "Shared UX hint" in prompt
    assert prompt.count("Admin-only UX hint") == 1
    admin_lines = [line for line in prompt.splitlines() if line.startswith("- Admin")]
    assert len(admin_lines) == store.UX_MAX_LESSONS_PER_SCOPE
    assert "Admin extra 0" not in prompt


def test_ux_story_generator_injects_profile_scoped_lessons(docs, monkeypatch):
    asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Portfolio hint",
            scope="profile",
            profile_id="vimalmenon",
            evidence="p",
        )
    )
    asyncio.run(
        store.add_lesson(
            "ux-designer",
            "Admin only hint",
            scope="profile",
            profile_id="admin",
            evidence="p",
        )
    )
    seen = []

    async def generate(prompt, system=""):
        seen.append(system)
        return json.dumps({"title": "", "description": "", "priority": 3})

    monkeypatch.setattr(ux_story_generator, "generate_text", generate)
    asyncio.run(
        ux_story_generator.generate_ux_candidate(
            "rec", "focus", [], profile="vimalmenon"
        )
    )
    assert "Portfolio hint" in seen[0]
    assert "Admin only hint" not in seen[0]


def test_lesson_kill_switch_and_profile_digest_routes(
    client, admin_headers, monkeypatch
):
    kill = {
        "global": False,
        "roles": [],
        "profiles": ["admin"],
        "shared": True,
        "scopes": {"profile:admin": True, "shared": True},
        "disabled": True,
        "reason": "maintenance",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    with patch("src.main.get_lesson_kill_switch", AsyncMock(return_value=kill)):
        response = client.get(
            "/api/v1/agent-lessons/kill-switch", headers=admin_headers
        )
    assert response.status_code == 200
    assert response.json()["profiles"] == ["admin"]
    assert response.json()["disabled"] is True

    with patch(
        "src.main.set_lesson_kill_switch", AsyncMock(return_value=kill)
    ) as setter:
        response = client.post(
            "/api/v1/agent-lessons/kill-switch",
            headers=admin_headers,
            json={"scope": "profile", "profile_id": "admin", "reason": "maintenance"},
        )
    assert response.status_code == 200
    setter.assert_awaited_once_with(
        scope="profile",
        scope_id="",
        disabled=True,
        reason="maintenance",
        agent_id="",
        profile_id="admin",
    )

    with patch(
        "src.main.digest_lessons_for_agent",
        AsyncMock(return_value={"changed": True}),
    ) as run:
        response = client.post(
            "/api/v1/agent-lessons/ux-designer/digest",
            headers=admin_headers,
            params={"profile_id": "admin", "dry_run": True},
        )
    assert response.status_code == 200
    run.assert_awaited_once_with(
        "ux-designer", max_lessons=3, dry_run=True, profile_id="admin"
    )

    with patch(
        "src.main.rollback_lessons", AsyncMock(return_value={"changed": True})
    ) as rollback:
        response = client.post(
            "/api/v1/agent-lessons/ux-designer/rollback",
            headers=admin_headers,
            json={"version": 1, "profile_id": "admin"},
        )
    assert response.status_code == 200
    rollback.assert_awaited_once_with(
        "ux-designer", version=1, dry_run=False, profile_id="admin"
    )

    with patch(
        "src.main.list_lesson_sets",
        AsyncMock(return_value={"versions": []}),
    ) as sets:
        response = client.get(
            "/api/v1/agent-lessons/ux-designer/sets",
            headers=admin_headers,
            params={"profile_id": "admin"},
        )
    assert response.status_code == 200
    sets.assert_awaited_once_with("ux-designer", profile_id="admin")
