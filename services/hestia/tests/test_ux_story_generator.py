import asyncio
import json
from unittest.mock import AsyncMock, patch

import ux_story_generator


def test_is_ux_story_title():
    assert ux_story_generator.is_ux_story({"title": "UX improvement: dashboard"})
    assert ux_story_generator.is_ux_story({"title": "add ux polish"})
    assert ux_story_generator.is_ux_story({"title": "plain", "labels": ["UX"]})
    assert not ux_story_generator.is_ux_story({"title": "linux networking"})
    assert not ux_story_generator.is_ux_story({"title": "plain", "labels": []})


def test_open_ux_stories_excludes_terminal():
    backlog = [
        {"identifier": "COM-1", "title": "UX: todo", "state": "Todo"},
        {"identifier": "COM-2", "title": "UX: done", "state": "Done"},
        {"identifier": "COM-3", "title": "plain", "state": "Todo"},
    ]

    result = ux_story_generator.open_ux_stories(backlog)

    assert [item["identifier"] for item in result] == ["COM-1"]


def test_open_ux_stories_ignores_non_prefixed_stories():
    backlog = [
        {"title": "UI/UX polish for dashboard", "state": "Todo"},
        {"title": "add ux polish", "state": "Todo"},
        {"title": "UX improvement: dashboard", "state": "Todo"},
        {"title": "linux networking", "state": "Todo"},
        {"title": "dashboard", "state": "Todo", "labels": ["ux"]},
    ]

    assert ux_story_generator.open_ux_stories(backlog) == []


def test_has_ux_prefix():
    assert ux_story_generator._has_ux_prefix("UX: nicer")
    assert ux_story_generator._has_ux_prefix("  ux: nicer")
    assert not ux_story_generator._has_ux_prefix("UI/UX dashboard")
    assert not ux_story_generator._has_ux_prefix("")


def test_ensure_ux_prefix():
    assert ux_story_generator.ensure_ux_prefix("Make it nicer") == "UX: Make it nicer"
    assert ux_story_generator.ensure_ux_prefix("UX: nicer") == "UX: nicer"
    assert ux_story_generator.ensure_ux_prefix("") == ""


def test_parse_candidate_json():
    candidate = ux_story_generator.parse_candidate(
        json.dumps({"title": "Improve it", "description": "d", "priority": 2})
    )
    assert candidate["title"] == "Improve it"

    fenced = ux_story_generator.parse_candidate(
        '```json\n{"title": "Improve it", "description": "d", "priority": 2}\n```'
    )
    assert fenced["title"] == "Improve it"

    assert ux_story_generator.parse_candidate('{"title": ""}') is None
    assert ux_story_generator.parse_candidate("not json") is None

    missing_description = ux_story_generator.parse_candidate(
        '{"title": "Improve it", "priority": 3}'
    )
    assert missing_description["description"] == ""


def test_cap_noop_when_at_cap():
    backlog = [
        {"identifier": "COM-1", "title": "UX: one", "state": "Todo"},
        {"identifier": "COM-2", "title": "UX: two", "state": "Todo"},
        {"identifier": "COM-3", "title": "UX: three", "state": "Todo"},
        {"identifier": "COM-4", "title": "UI/UX dashboard", "state": "Todo"},
    ]
    suggest_next = AsyncMock()
    create_story = AsyncMock()

    with (
        patch("ux_story_generator.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("ux_story_generator.put_item", new=AsyncMock()),
        patch("ux_story_generator.suggest_next", new=suggest_next),
        patch("po.create_story", new=create_story),
    ):
        result = asyncio.run(ux_story_generator.run_ux_story_generation())
        del backlog[0]["identifier"]
        result_without_identifier = asyncio.run(
            ux_story_generator.run_ux_story_generation()
        )

    reason = "cap: 3 open UX stories already at cap of 3"
    assert result["created_identifier"] is None
    assert result["reason"] == f"{reason} (COM-1, COM-2, COM-3)"
    assert result_without_identifier == {"created_identifier": None, "reason": reason}
    suggest_next.assert_not_awaited()
    create_story.assert_not_awaited()


def test_dedupe_noop_when_overlap():
    backlog = [{"title": "UX: improve dashboard filters", "state": "Todo"}]

    with (
        patch("ux_story_generator.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("ux_story_generator.put_item", new=AsyncMock()),
        patch(
            "ux_story_generator.suggest_next",
            new=AsyncMock(
                return_value={
                    "recommendation": "improve filters",
                    "oracle_focus": "",
                    "backlog": [],
                }
            ),
        ),
        patch(
            "ux_story_generator.generate_text",
            new=AsyncMock(
                return_value=json.dumps(
                    {
                        "title": "improve dashboard filters",
                        "description": "d",
                        "priority": 3,
                    }
                )
            ),
        ),
        patch("po.create_story", new=AsyncMock()) as create_story,
    ):
        result = asyncio.run(ux_story_generator.run_ux_story_generation())

    assert result["reason"].startswith("dedupe")
    create_story.assert_not_awaited()


def test_suppress_noop_when_no_candidate():
    with (
        patch("ux_story_generator.get_backlog", new=AsyncMock(return_value=[])),
        patch("ux_story_generator.put_item", new=AsyncMock()),
        patch(
            "ux_story_generator.suggest_next",
            new=AsyncMock(
                return_value={"recommendation": "x", "oracle_focus": "", "backlog": []}
            ),
        ),
        patch(
            "ux_story_generator.generate_text",
            new=AsyncMock(
                return_value='{"title": "", "description": "", "priority": 3}'
            ),
        ),
        patch("po.create_story", new=AsyncMock()) as create_story,
    ):
        result = asyncio.run(ux_story_generator.run_ux_story_generation())

    assert result["reason"].startswith("suppress")
    create_story.assert_not_awaited()


def test_stores_suggestion_when_new_candidate():
    with (
        patch("ux_story_generator.get_backlog", new=AsyncMock(return_value=[])),
        patch("ux_story_generator.put_item", new=AsyncMock()) as put_item,
        patch(
            "ux_story_generator.suggest_next",
            new=AsyncMock(
                return_value={
                    "recommendation": "add data freshness",
                    "oracle_focus": "",
                    "backlog": [],
                }
            ),
        ),
        patch(
            "ux_story_generator.generate_text",
            new=AsyncMock(
                return_value=json.dumps(
                    {
                        "title": "add data freshness indicators",
                        "description": "d",
                        "priority": 3,
                    }
                )
            ),
        ),
        patch("po_status.list_suggestions", new=AsyncMock(return_value=[])),
        patch(
            "scope_profiles.get_active_story_profile",
            new=AsyncMock(return_value="completeautomate"),
        ),
        patch(
            "po_status.create_ux_suggestion",
            new=AsyncMock(return_value={"id": "ux-42"}),
        ) as store,
        patch("po.create_story", new_callable=AsyncMock) as create_story,
    ):
        result = asyncio.run(ux_story_generator.run_ux_story_generation())

    assert result == {
        "created_identifier": None,
        "reason": "suggested: ux-42",
        "suggestion_id": "ux-42",
    }
    store.assert_awaited_once_with(
        "UX: add data freshness indicators",
        "d",
        profile="completeautomate",
        screen="",
        viewport="",
        severity="medium",
        evidence_screenshot_ids=[],
        priority=3,
        source="UX Designer",
    )
    create_story.assert_not_awaited()
    put_item.assert_awaited_once()
    assert put_item.call_args.kwargs["suggestion_id"] == "ux-42"
    assert put_item.call_args.kwargs["created_identifier"] is None
