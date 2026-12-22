import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from designer_agent import (
    MAX_LIMIT,
    find_review_for_screenshot,
    format_review_content,
    is_review_current,
    review_target,
    run_designer_review,
    screenshot_label,
)


def run(coro):
    return asyncio.run(coro)


def screenshot(screenshot_id="s1", **fields):
    return {
        "id": screenshot_id,
        "scene": "Dashboard",
        "website": "admin",
        "viewport": "desktop",
        "scope": "screen",
        "created_at": "2026-01-02T00:00:00Z",
        **fields,
    }


def review(**fields):
    return {
        "id": "r1",
        "profile": "admin",
        "target": "screenshot:s1",
        "version": 1,
        "updated_at": "2026-01-03T00:00:00Z",
        **fields,
    }


def test_format_review_content_and_helpers():
    decision, rationale = format_review_content(
        screenshot(),
        {
            "standards_article": "custom-standards",
            "suggestions": [
                {
                    "title": "Use a Card",
                    "description": "Group related content.",
                    "severity": "high",
                    "component": "Card",
                    "standard": "Hierarchy",
                },
                {
                    "title": "Improve spacing",
                    "description": "Add breathing room.",
                    "severity": "low",
                    "component": "",
                    "standard": "Spacing",
                },
            ],
            "warnings": ["vision was uncertain"],
        },
    )
    assert decision == "Apply 2 UI/UX improvements"
    assert "Screenshot: Dashboard (s1)" in rationale
    assert "Website: admin · Viewport: desktop · Scope: screen" in rationale
    assert "Standards article: custom-standards" in rationale
    assert "[high] Use a Card — Group related content." in rationale
    assert "Component: Card · Standard: Hierarchy" in rationale
    assert "Standard: Spacing" in rationale
    assert "Warnings:\n- vision was uncertain" in rationale

    decision, rationale = format_review_content(
        screenshot(),
        {"suggestions": [], "warnings": ["none"]},
    )
    assert decision == "No UI/UX changes suggested"
    assert "No suggestions returned." in rationale
    assert "Warnings:\n- none" in rationale
    assert review_target("x") == "screenshot:x"


def test_screenshot_label_fallbacks():
    assert screenshot_label({"scene": "scene", "name": "name", "id": "id"}) == "scene"
    assert screenshot_label({"name": "name", "id": "id"}) == "name"
    assert screenshot_label({"id": "id"}) == "id"
    assert screenshot_label({}) == "screenshot"


def test_review_freshness_and_lookup():
    assert is_review_current(review(updated_at="2026-01-02T00:00:00Z"), screenshot())
    assert not is_review_current(
        review(updated_at="2026-01-01T00:00:00Z"), screenshot()
    )
    assert is_review_current(review(updated_at="bad"), screenshot(created_at="bad"))
    assert is_review_current(
        review(updated_at="2026-01-01"), screenshot(created_at=None)
    )
    assert not is_review_current({"id": "r1"}, screenshot())
    assert not is_review_current(None, screenshot())
    assert (
        find_review_for_screenshot([{"target": "unrelated"}, {"target": "s1"}], "s1")[
            "target"
        ]
        == "s1"
    )
    assert find_review_for_screenshot([{"target": "screenshot:s1"}], "s1")
    assert find_review_for_screenshot([{"target": "screenshot:s2"}], "s1") is None


def test_run_creates_review_and_respects_limit():
    records = [screenshot("old", created_at="2026-01-01"), screenshot("s1")]
    suggestions = {
        "suggestions": [
            {"title": "A", "description": "B", "severity": "high"},
            {"title": "C", "description": "D", "severity": "low"},
        ],
        "standards_article": "design-standards",
    }
    with (
        patch("designer_agent.list_reviews", new=AsyncMock(return_value=[])),
        patch("designer_agent.list_screenshots", new=AsyncMock(return_value=records)),
        patch(
            "designer_agent.generate_suggestions",
            new=AsyncMock(return_value=suggestions),
        ),
        patch(
            "designer_agent.create_review",
            new=AsyncMock(return_value={"id": "r1", "version": 1}),
        ) as create,
    ):
        result = run(run_designer_review(limit=1, force=True))
    assert result["reviewed"] == 1
    assert result["created"] == 1
    assert create.await_args.kwargs["target"] == "screenshot:s1"
    assert create.await_args.args[0] == "Design review: Dashboard"
    assert create.await_args.kwargs["author"] == "UX Designer"
    assert "Apply 2 UI/UX improvements" in create.await_args.kwargs["decision"]


def test_run_skips_current_and_updates_stale():
    current = review()
    with (
        patch("designer_agent.list_reviews", new=AsyncMock(return_value=[current])),
        patch(
            "designer_agent.list_screenshots",
            new=AsyncMock(return_value=[screenshot()]),
        ),
        patch("designer_agent.generate_suggestions", new=AsyncMock()) as generate,
        patch("designer_agent.update_review", new=AsyncMock()) as update,
    ):
        result = run(run_designer_review())
    assert result["skipped"] == 1
    generate.assert_not_awaited()
    update.assert_not_awaited()

    stale = review(updated_at="2025-01-01T00:00:00Z")
    with (
        patch("designer_agent.list_reviews", new=AsyncMock(return_value=[stale])),
        patch(
            "designer_agent.list_screenshots",
            new=AsyncMock(return_value=[screenshot()]),
        ),
        patch(
            "designer_agent.generate_suggestions",
            new=AsyncMock(return_value={"suggestions": []}),
        ),
        patch(
            "designer_agent.update_review",
            new=AsyncMock(return_value={"id": "r1", "version": 2}),
        ) as update,
    ):
        result = run(run_designer_review())
    assert result["updated"] == 1
    assert update.await_args.kwargs == {
        "decision": "No UI/UX changes suggested",
        "rationale": update.await_args.kwargs["rationale"],
        "author": "UX Designer",
        "status": "proposed",
    }


def test_specific_ids_dedupes_and_fail_soft():
    async def get(identifier):
        if identifier == "missing":
            raise UpstreamError("not found")
        return screenshot(identifier)

    with (
        patch("designer_agent.list_reviews", new=AsyncMock(return_value=[])),
        patch("designer_agent.get_screenshot", new=get),
        patch(
            "designer_agent.generate_suggestions",
            new=AsyncMock(return_value={"suggestions": []}),
        ),
        patch(
            "designer_agent.create_review",
            new=AsyncMock(
                side_effect=lambda *args, **kwargs: {"id": args[0], "version": 1}
            ),
        ) as create,
    ):
        result = run(run_designer_review(screenshot_ids=["s1", "s1", "missing"]))
    assert result["created"] == 1
    assert result["failed"] == 1
    assert any("missing" in error for error in result["errors"])
    assert create.await_count == 1


def test_per_screenshot_failure_and_limit_clamping():
    records = [
        screenshot(str(index), created_at=f"2026-01-{index + 1:02d}")
        for index in range(30)
    ]

    async def suggest(identifier, **kwargs):
        if identifier == "29":
            raise RuntimeError("vision failed")
        return {"suggestions": []}

    with (
        patch("designer_agent.list_reviews", new=AsyncMock(return_value=[])),
        patch("designer_agent.list_screenshots", new=AsyncMock(return_value=records)),
        patch("designer_agent.generate_suggestions", new=suggest),
        patch(
            "designer_agent.create_review",
            new=AsyncMock(return_value={"id": "r", "version": 1}),
        ),
    ):
        result = run(run_designer_review(limit=100, force=True))
    assert len(result["results"]) == MAX_LIMIT
    assert result["failed"] == 1

    with patch(
        "designer_agent.list_reviews", new=AsyncMock(side_effect=UpstreamError("clio"))
    ):
        with pytest.raises(UpstreamError):
            run(run_designer_review())
