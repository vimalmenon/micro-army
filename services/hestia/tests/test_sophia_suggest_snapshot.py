import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import sophia_routes


def test_refresh_suggest_snapshot_uses_limit_20_and_persists_focus_first_order():
    identifiers = [
        *(f"FOCUS-{i}" for i in range(1, 6)),
        *(f"OTHER-{i}" for i in range(1, 16)),
    ]
    result = {
        "recommendation": "Focus first",
        "focus_mapped": True,
        "total_available": 42,
        "backlog_truncated": True,
        "backlog": [
            {
                "identifier": story_id,
                "title": f"Title {story_id}",
                "priority": 2,
                "epic": None,
            }
            for story_id in identifiers
        ],
    }

    with (
        patch(
            "sophia_routes.suggest_next",
            new=AsyncMock(return_value=result),
        ) as suggest,
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch(
            "sophia_routes.put_item",
            new=AsyncMock(return_value={"ok": True}),
        ) as put_item,
    ):
        summary = asyncio.run(sophia_routes.refresh_suggest_snapshot())

    suggest.assert_awaited_once_with(limit=20)
    put_item.assert_awaited_once()
    assert put_item.await_args.args == ("po", "suggest-next-snapshot")
    kwargs = put_item.await_args.kwargs
    assert kwargs["backlog"] == result["backlog"]
    assert len(kwargs["backlog"]) == 20
    assert [story["identifier"] for story in kwargs["backlog"]] == identifiers
    assert kwargs["recommendation"] == "Focus first"
    assert kwargs["focus_mapped"] is True
    assert kwargs["backlog_truncated"] is True
    assert kwargs["total_available"] == 42
    assert datetime.fromisoformat(kwargs["created_at"]).tzinfo is not None
    assert datetime.fromisoformat(kwargs["updated_at"]).tzinfo is not None
    assert kwargs["created_at"] == kwargs["updated_at"] == kwargs["computed_at"]
    assert summary == {"ok": True}


def test_refresh_suggest_snapshot_preserves_existing_created_at():
    earlier = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    existing = {"created_at": earlier, "backlog": []}

    with (
        patch(
            "sophia_routes.get_item",
            new=AsyncMock(return_value=existing),
        ) as get_item,
        patch(
            "sophia_routes.suggest_next",
            new=AsyncMock(return_value={"backlog": []}),
        ),
        patch(
            "sophia_routes.put_item",
            new=AsyncMock(return_value={"ok": True}),
        ) as put_item,
    ):
        asyncio.run(sophia_routes.refresh_suggest_snapshot())

    get_item.assert_awaited_once_with("po", "suggest-next-snapshot")
    kwargs = put_item.await_args.kwargs
    assert kwargs["created_at"] == existing["created_at"]
    assert kwargs["updated_at"] != kwargs["created_at"]
    assert datetime.fromisoformat(kwargs["created_at"]).tzinfo is not None
    assert datetime.fromisoformat(kwargs["updated_at"]).tzinfo is not None


def test_refresh_suggest_snapshot_is_fail_soft_on_get_item_error():
    with (
        patch(
            "sophia_routes.get_item",
            new=AsyncMock(side_effect=RuntimeError("clio down")),
        ),
        patch(
            "sophia_routes.suggest_next",
            new=AsyncMock(return_value={"backlog": []}),
        ),
        patch(
            "sophia_routes.put_item",
            new=AsyncMock(return_value={}),
        ) as put_item,
    ):
        asyncio.run(sophia_routes.refresh_suggest_snapshot())

    put_item.assert_awaited_once()
    kwargs = put_item.await_args.kwargs
    assert datetime.fromisoformat(kwargs["created_at"]).tzinfo is not None
    assert datetime.fromisoformat(kwargs["updated_at"]).tzinfo is not None
