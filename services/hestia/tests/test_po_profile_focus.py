import asyncio
import random
from unittest.mock import AsyncMock

import po
import pytest
import scope_profiles


@pytest.fixture
def profile_context(monkeypatch):
    context = {
        "profile": "vimalmenon",
        "exists": True,
        "focus": None,
        "focus_feature": None,
        "in_scope": [],
        "out_of_scope": [],
    }
    monkeypatch.setattr(po, "get_active_profile_focus", AsyncMock(return_value=context))
    return context


def test_get_focus_prefers_active_profile(profile_context, monkeypatch):
    profile_context.update(focus=" SEO growth ", focus_feature="SEO")
    global_focus = AsyncMock(return_value="GLOBAL")
    monkeypatch.setattr(po, "get_active_focus_area", global_focus)

    assert asyncio.run(po.get_focus()) == "SEO growth"
    global_focus.assert_not_awaited()


def test_get_focus_ignores_inactive_profile_and_preserves_fallbacks(monkeypatch):
    stored = {
        "active_profile": "admin",
        "profiles": {
            "admin": {"name": "admin"},
            "vimalmenon": {"name": "vimalmenon", "focus": "Other profile focus"},
        },
    }
    monkeypatch.setattr(
        scope_profiles, "get_item_strict", AsyncMock(return_value=stored)
    )
    global_focus = AsyncMock(side_effect=["Backup", None])
    legacy = AsyncMock(return_value={"focus": "Legacy focus"})
    monkeypatch.setattr(po, "get_active_focus_area", global_focus)
    monkeypatch.setattr(po, "get_item", legacy)

    assert asyncio.run(po.get_focus("user-123")) == "Backup"
    legacy.assert_not_awaited()
    assert asyncio.run(po.get_focus("user-123")) == "Legacy focus"
    legacy.assert_awaited_once_with("po", "focus:user-123")


def _story(identifier, title, priority=2):
    labels = []
    lowered = title.casefold()
    for profile in ("admin", "vimalmenon", "completeautomate"):
        if lowered.startswith(f"[{profile}]"):
            labels.append(f"profile:{profile}")
            break
    return {
        "identifier": identifier,
        "title": title,
        "labels": labels,
        "state": "Ready",
        "parent": "MAIN",
        "priority": priority,
    }


@pytest.fixture
def pick_dependencies(monkeypatch):
    backlog = [
        _story("COM-1", "[vimalmenon] Improve discovery", priority=3),
        _story("COM-2", "Document the platform", priority=1),
        _story("COM-3", "[admin] Private initiative", priority=1),
    ]
    monkeypatch.setattr(po, "get_backlog", AsyncMock(return_value=backlog))
    monkeypatch.setattr(
        po,
        "list_story_features",
        AsyncMock(return_value={"COM-1": "SEO", "COM-2": "Wiki", "COM-3": "SEO"}),
    )
    monkeypatch.setattr(po, "analysis_for_story", AsyncMock(return_value=None))
    monkeypatch.setattr(po, "get_allocations", AsyncMock(return_value={}))
    monkeypatch.setattr(po, "record_profile_usage", AsyncMock())
    monkeypatch.setattr(po, "get_active_focus_area", AsyncMock(return_value=None))
    monkeypatch.setattr(po, "get_active_focus_feature", AsyncMock(return_value=None))
    monkeypatch.setattr(po, "get_item", AsyncMock(return_value=None))
    monkeypatch.setattr(
        po, "oracle_focus", AsyncMock(return_value={"focus": "GLOBAL FOCUS"})
    )
    generate = AsyncMock(return_value="Recommend COM-3")
    monkeypatch.setattr(po, "generate_text", generate)
    return generate


def test_pick_uses_profile_focus_and_rejects_other_profiles(
    profile_context, pick_dependencies
):
    profile_context.update(focus="Organic growth", focus_feature="SEO")

    result = asyncio.run(po.suggest_next(rng=random.Random(1)))

    prompt = pick_dependencies.await_args.args[0]
    assert "Organic growth" in prompt
    assert "GLOBAL FOCUS" not in prompt
    assert "COM-3" not in prompt
    assert result["oracle_focus"] == "Organic growth"
    assert [item["identifier"] for item in result["backlog"]] == ["COM-1", "COM-2"]
    assert result["backlog"][0]["factors"]["focus_match"] is True
    assert "COM-1" in result["recommendation"]
    assert "COM-3" not in result["recommendation"]
    po.get_active_profile_focus.assert_awaited_once()
    po.get_active_focus_area.assert_not_awaited()


def test_profile_scope_features_prioritize_before_limit(
    profile_context, pick_dependencies, monkeypatch
):
    profile_context.update(
        in_scope=["SEO", "route:/wiki", "param:wiki"], out_of_scope=["Wiki"]
    )
    allocations = AsyncMock(
        return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    )
    monkeypatch.setattr(po, "get_allocations", allocations)
    pick_dependencies.return_value = "Pick a story."

    result = asyncio.run(po.suggest_next(limit=1))

    assert [item["identifier"] for item in result["backlog"]] == ["COM-1"]
    assert result["total_available"] == 2
    assert result["backlog_truncated"] is True
    assert result["allocation_weighted"] is True
    assert result["backlog"][0]["factors"]["allocation_weight"] == 30
    po.record_profile_usage.assert_awaited_once_with("vimalmenon", "po_pick")
    po.get_active_profile_focus.assert_awaited_once()


def test_pick_resolves_profile_focus_without_explicit_feature(
    profile_context, pick_dependencies
):
    profile_context["focus"] = "SEO growth"
    pick_dependencies.return_value = "Improve discovery."

    result = asyncio.run(po.suggest_next(limit=1))

    assert result["backlog"][0]["identifier"] == "COM-1"
    assert result["backlog"][0]["factors"]["focus_match"] is True


@pytest.mark.parametrize("save_error", [None, RuntimeError("store unavailable")])
def test_propose_focus_only_for_active_profile(
    profile_context, pick_dependencies, monkeypatch, save_error
):
    profile_context.update(
        label="Personal scope",
        scope_text="Grow the audience",
        in_scope=["Editorial planning"],
        out_of_scope=["Paid ads"],
    )
    get_focus = AsyncMock(return_value="SEO")
    save = AsyncMock(side_effect=save_error)
    set_global = AsyncMock()
    monkeypatch.setattr(po, "get_focus", get_focus)
    monkeypatch.setattr(po, "set_profile_focus", save)
    monkeypatch.setattr(po, "set_active_focus_area", set_global)
    pick_dependencies.return_value = (
        '{"focus":" Content Strategy ","reasoning":" Plan useful editorial work. "}'
    )

    result = asyncio.run(po.propose_focus("user-123"))

    prompt = pick_dependencies.await_args.args[0]
    for text in (
        "Personal scope (vimalmenon)",
        "Grow the audience",
        "Editorial planning",
        "Paid ads",
        "Current focus: SEO",
        "COM-1",
        "COM-2",
    ):
        assert text in prompt
    assert "COM-3" not in prompt
    get_focus.assert_awaited_once_with("user-123", profile_context=profile_context)
    save.assert_awaited_once_with("vimalmenon", "Content Strategy", "Content Strategy")
    set_global.assert_not_awaited()
    assert result == {
        "profile": "vimalmenon",
        "focus": "Content Strategy",
        "reasoning": "Plan useful editorial work.",
        "feature": "Content Strategy",
        "recorded": save_error is None,
    }


def test_propose_focus_without_active_profile_does_not_generate(
    pick_dependencies, monkeypatch
):
    monkeypatch.setattr(
        po, "get_active_profile_focus", AsyncMock(side_effect=RuntimeError("offline"))
    )

    assert asyncio.run(po.propose_focus()) == {
        "profile": None,
        "focus": "",
        "reasoning": "",
        "feature": None,
        "recorded": False,
        "error": "no active scope profile",
    }
    pick_dependencies.assert_not_awaited()


def test_propose_focus_does_not_save_empty_model_response(
    profile_context, pick_dependencies, monkeypatch
):
    profile_context["focus"] = "SEO"
    pick_dependencies.return_value = '{"focus": 42, "reasoning": "No suggestion."}'
    save = AsyncMock()
    monkeypatch.setattr(po, "set_profile_focus", save)

    result = asyncio.run(po.propose_focus())

    assert result["focus"] == ""
    assert result["recorded"] is False
    save.assert_not_awaited()


def test_set_profile_focus_round_trips_and_preserves_other_profiles(monkeypatch):
    allocations = {"admin": 10, "vimalmenon": 40, "completeautomate": 50}
    stored = {
        "active_profile": "vimalmenon",
        "allocations": allocations,
        "profiles": {
            "admin": {"name": "admin", "focus": "Independent", "focus_feature": "Wiki"},
            "vimalmenon": {
                "name": "vimalmenon",
                "label": "Personal",
                "updated_at": "old",
            },
        },
    }

    async def persist(app, id_, **fields):
        stored.update(fields)
        return stored

    read = AsyncMock(return_value=stored)
    write = AsyncMock(side_effect=persist)
    monkeypatch.setattr(scope_profiles, "get_item_strict", read)
    monkeypatch.setattr(scope_profiles, "get_item", read)
    monkeypatch.setattr(scope_profiles, "put_item", write)
    monkeypatch.setattr(scope_profiles, "record_profile_change", AsyncMock())

    saved = asyncio.run(po.set_profile_focus("vimalmenon", " SEO growth ", "SEO"))
    assert saved["focus"] == "SEO growth"
    assert saved["updated_at"] != "old"
    asyncio.run(scope_profiles.update_profile("vimalmenon", label="New label"))

    assert asyncio.run(scope_profiles.get_active_profile_focus()) == {
        "profile": "vimalmenon",
        "exists": True,
        "label": "New label",
        "scope_text": "",
        "in_scope": [],
        "out_of_scope": [],
        "focus": "SEO growth",
        "focus_feature": "SEO",
    }
    assert asyncio.run(scope_profiles.get_allocations()) == allocations
    other = asyncio.run(scope_profiles.get_profile("admin"))
    assert other["focus"] == "Independent"
    assert other["focus_feature"] == "Wiki"


@pytest.mark.parametrize(
    ("in_scope", "expected"),
    [(["FOCUS:  ", "Focus: SEO: growth", "focus: later"], "SEO: growth"), ([], "Wiki")],
)
def test_active_profile_scope_marker_fallback(monkeypatch, in_scope, expected):
    stored = {
        "active_profile": "admin",
        "profiles": {
            "admin": {
                "name": "admin",
                "focus": 42,
                "focus_feature": ["invalid"],
                "in_scope": in_scope,
                "out_of_scope": ["focus: Wiki"],
            }
        },
    }
    monkeypatch.setattr(
        scope_profiles, "get_item_strict", AsyncMock(return_value=stored)
    )

    context = asyncio.run(scope_profiles.get_active_profile_focus())

    assert context["focus"] == expected
    assert context["focus_feature"] is None


def test_profile_focus_empty_on_read_failure_or_missing_active(monkeypatch, caplog):
    read = AsyncMock(
        side_effect=[
            RuntimeError("offline"),
            {"active_profile": "missing", "profiles": {"admin": {"name": "admin"}}},
            {"profiles": {"default": {"name": "default", "focus": "Not active"}}},
        ]
    )
    monkeypatch.setattr(scope_profiles, "get_item_strict", read)
    empty = {
        "profile": None,
        "exists": False,
        "label": "",
        "scope_text": "",
        "in_scope": [],
        "out_of_scope": [],
        "focus": None,
        "focus_feature": None,
    }

    assert asyncio.run(scope_profiles.get_active_profile_focus()) == empty
    assert "failed to load active profile focus: offline" in caplog.text
    assert asyncio.run(scope_profiles.get_active_profile_focus()) == {
        **empty,
        "profile": "missing",
    }
    assert asyncio.run(scope_profiles.get_active_profile_focus()) == empty


@pytest.mark.parametrize(
    ("profile", "focus", "error"),
    [
        (" ", "SEO", "profile name is required"),
        ("admin", " ", "profile focus is required"),
        ("missing", "SEO", "profile missing not found"),
    ],
)
def test_set_profile_focus_rejects_invalid_input(monkeypatch, profile, focus, error):
    monkeypatch.setattr(scope_profiles, "get_item_strict", AsyncMock(return_value=None))
    write = AsyncMock()
    monkeypatch.setattr(scope_profiles, "put_item", write)

    with pytest.raises(ValueError, match=error):
        asyncio.run(scope_profiles.set_profile_focus(profile, focus))

    write.assert_not_awaited()
