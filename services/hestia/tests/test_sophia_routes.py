import asyncio
import inspect
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
import sophia_routes


def test_refresh_suggest_snapshot_passes_limit_20_persists_app_id_key_and_iso_timestamps():
    metadata = {
        "recommendation": "Focus first",
        "focus_mapped": True,
        "total_available": 42,
        "backlog_truncated": True,
    }
    result = {
        **metadata,
        "backlog": [
            {"identifier": f"COM-{i}", "title": f"Story {i}", "priority": 2}
            for i in range(1, 21)
        ],
    }

    with (
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch(
            "sophia_routes.suggest_next", new=AsyncMock(return_value=result)
        ) as suggest,
        patch(
            "sophia_routes.put_item", new=AsyncMock(return_value={"ok": True})
        ) as put_item,
    ):
        summary = asyncio.run(sophia_routes.refresh_suggest_snapshot())

    suggest.assert_awaited_once_with(limit=20)
    put_item.assert_awaited_once()
    assert sophia_routes.SUGGEST_SNAPSHOT_APP == "po"
    assert sophia_routes.SUGGEST_SNAPSHOT_ID == "suggest-next-snapshot"
    assert put_item.await_args.args == ("po", "suggest-next-snapshot")
    kwargs = put_item.await_args.kwargs
    for field in ("created_at", "updated_at", "computed_at"):
        assert datetime.fromisoformat(kwargs[field]).tzinfo is not None
    assert kwargs["created_at"] == kwargs["updated_at"] == kwargs["computed_at"]
    assert {key: kwargs[key] for key in metadata} == metadata
    assert summary == {"ok": True}


@pytest.mark.parametrize(("size", "expected_size"), [(25, 20), (3, 3)])
def test_refresh_suggest_snapshot_preserves_focus_first_order_and_caps_payload_at_20(
    size, expected_size
):
    identifiers = ["COM-9", "COM-3", "VIM-1"] + [
        f"ADM-{i}" for i in range(22, 0, -1)
    ]
    result = {
        "backlog": [
            {"identifier": identifier, "title": f"Story {identifier}", "priority": 2}
            for identifier in identifiers[:size]
        ],
    }

    with (
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch(
            "sophia_routes.suggest_next", new=AsyncMock(return_value=result)
        ) as suggest,
        patch(
            "sophia_routes.put_item", new=AsyncMock(return_value={"ok": True})
        ) as put_item,
    ):
        asyncio.run(sophia_routes.refresh_suggest_snapshot())

    suggest.assert_awaited_once_with(limit=20)
    put_item.assert_awaited_once()
    backlog = put_item.await_args.kwargs["backlog"]
    assert len(backlog) == expected_size
    assert len(backlog) <= sophia_routes.SUGGEST_SNAPSHOT_LIMIT == 20
    assert [story["identifier"] for story in backlog] == identifiers[:expected_size]
    assert backlog == result["backlog"][:expected_size]


def test_build_focus_backlog_is_module_level_typed_and_documented():
    helper = sophia_routes.build_focus_backlog
    assert callable(helper)
    assert inspect.signature(helper).return_annotation is not inspect.Signature.empty
    assert inspect.getdoc(helper)

    identifiers = [f"COM-{i}" for i in range(25, 0, -1)]
    result = {
        "backlog": [
            {"identifier": identifier, "analysisTruncated": True}
            for identifier in identifiers
        ],
    }

    assert helper(result)["backlog"] == [
        {"identifier": identifier, "analysis_truncated": True}
        for identifier in identifiers[:20]
    ]
