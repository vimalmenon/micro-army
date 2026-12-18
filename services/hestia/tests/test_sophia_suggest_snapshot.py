import asyncio
import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import sophia_routes
from athena_client import UpstreamError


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


def test_refresh_suggest_snapshot_persists_20_items_flags_and_round_trips_order():
    identifiers = [
        "VIM-4",
        "ADM-2",
        "COM-9",
        "VIM-1",
        "ADM-8",
        "COM-3",
        "ADM-12",
        "VIM-7",
        "COM-11",
        "ADM-5",
        "COM-2",
        "VIM-10",
        "ADM-1",
        "COM-6",
        "VIM-3",
        "ADM-9",
        "VIM-2",
        "COM-4",
        "ADM-6",
        "COM-1",
    ]
    result = {
        "recommendation": "Pick VIM-4",
        "pick_reason": "VIM-4 matches the current focus",
        "focus_mapped": True,
        "total_available": 57,
        "backlog_truncated": True,
        "backlog": [
            {
                "identifier": story_id,
                "title": f"Title {story_id}",
                "priority": 2,
                "epic": "Focus" if i < 5 else "Other",
                "factors": {"focus_match": i < 5},
                "analysis_truncated": i >= 5,
            }
            for i, story_id in enumerate(identifiers)
        ],
    }

    with (
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch(
            "sophia_routes.suggest_next", new=AsyncMock(return_value=result)
        ) as suggest,
        patch(
            "sophia_routes.put_item",
            new=AsyncMock(return_value={"ok": True}),
        ) as put_item,
    ):
        summary = asyncio.run(sophia_routes.refresh_suggest_snapshot())

    suggest.assert_awaited_once_with(limit=20)
    assert sophia_routes.SUGGEST_SNAPSHOT_LIMIT == 20
    put_item.assert_awaited_once()
    assert put_item.await_args.args == ("po", "suggest-next-snapshot")
    kwargs = put_item.await_args.kwargs
    expected_flags = [False] * 5 + [True] * 15
    assert len(kwargs["backlog"]) == 20
    assert [story["identifier"] for story in kwargs["backlog"]] == identifiers
    assert kwargs["backlog"] == result["backlog"]
    assert [
        story["analysis_truncated"] for story in kwargs["backlog"]
    ] == expected_flags
    assert kwargs["pick_reason"] == result["pick_reason"]
    assert summary == {"ok": True}
    for field in ("created_at", "updated_at", "computed_at"):
        assert datetime.fromisoformat(kwargs[field]).tzinfo is not None

    parsed = sophia_routes._read_suggest_snapshot_backlog(kwargs)
    assert len(parsed) == 20
    assert [item.identifier for item in parsed] == identifiers
    assert [item.analysis_truncated for item in parsed] == expected_flags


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


@pytest.mark.parametrize("item_count", [3, 20])
def test_refresh_suggest_snapshot_logs_info_with_item_count(caplog, item_count):
    result = {
        "backlog": [
            {"identifier": f"COM-{i}", "title": f"T{i}", "priority": 2, "epic": None}
            for i in range(1, item_count + 1)
        ],
        "recommendation": "Pick COM-1",
    }

    with (
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch("sophia_routes.suggest_next", new=AsyncMock(return_value=result)),
        patch("sophia_routes.put_item", new=AsyncMock(return_value={"ok": True})),
        caplog.at_level(logging.INFO, logger="sophia_routes"),
    ):
        asyncio.run(sophia_routes.refresh_suggest_snapshot())

    assert (
        "sophia_routes",
        logging.INFO,
        f"refreshed suggest-next snapshot with {item_count} items",
    ) in caplog.record_tuples


def test_refresh_suggest_snapshot_logs_error_and_degrades_on_upstream_failure(caplog):
    _assert_degraded_refresh(
        caplog,
        AsyncMock(side_effect=RuntimeError("suggest upstream down")),
        "suggest upstream down",
    )


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (["bad"], "suggest_next result must be a dict"),
        ({"backlog": "nope"}, "suggest_next backlog must be a list"),
        ("bad", "suggest_next result must be a dict"),
    ],
)
def test_refresh_suggest_snapshot_logs_error_and_degrades_on_malformed_suggest_next(
    caplog, result, expected
):
    _assert_degraded_refresh(caplog, AsyncMock(return_value=result), expected)


def test_refresh_suggest_snapshot_logs_error_and_degrades_on_upstream_error(caplog):
    _assert_degraded_refresh(
        caplog,
        AsyncMock(side_effect=UpstreamError("suggest upstream down")),
        "suggest upstream down",
    )


def _assert_degraded_refresh(caplog, suggest_next, expected):
    with (
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch("sophia_routes.suggest_next", new=suggest_next),
        patch(
            "sophia_routes.put_item",
            new=AsyncMock(return_value={"ok": True}),
        ) as put_item,
        caplog.at_level(logging.INFO, logger="sophia_routes"),
    ):
        result = asyncio.run(sophia_routes.refresh_suggest_snapshot())

    assert result == {"ok": True}
    assert (
        "sophia_routes",
        logging.ERROR,
        f"failed to refresh suggest-next snapshot: {expected}",
    ) in caplog.record_tuples
    assert (
        "sophia_routes",
        logging.INFO,
        "refreshed suggest-next snapshot with 0 items",
    ) in caplog.record_tuples
    put_item.assert_awaited_once()
    kwargs = put_item.await_args.kwargs
    assert kwargs["backlog"] == []
    for field in ("created_at", "updated_at", "computed_at"):
        assert datetime.fromisoformat(kwargs[field]).tzinfo is not None


def test_refresh_suggest_snapshot_degraded_refresh_preserves_created_at():
    earlier = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with (
        patch(
            "sophia_routes.get_item",
            new=AsyncMock(return_value={"created_at": earlier}),
        ),
        patch(
            "sophia_routes.suggest_next",
            new=AsyncMock(side_effect=RuntimeError("suggest upstream down")),
        ),
        patch(
            "sophia_routes.put_item",
            new=AsyncMock(return_value={"ok": True}),
        ) as put_item,
    ):
        asyncio.run(sophia_routes.refresh_suggest_snapshot())

    kwargs = put_item.await_args.kwargs
    assert kwargs["created_at"] == earlier
    assert kwargs["updated_at"] != kwargs["created_at"]
