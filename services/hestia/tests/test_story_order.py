import asyncio
from unittest.mock import AsyncMock, patch

import po
from athena_client import UpstreamError
from po import get_story_order, reorder_story


def test_po_backlog_returns_items_sorted_by_sort_order(client):
    items = [
        {"identifier": "COM-3", "title": "Third", "priority": 2},
        {"identifier": "COM-1", "title": "First", "priority": 3},
        {"identifier": "COM-2", "title": "Second", "priority": 1},
    ]
    with (
        patch("sophia_routes.get_backlog", new=AsyncMock(return_value=items)),
        patch.object(
            po,
            "get_story_order",
            new=AsyncMock(return_value={"COM-2": 0, "COM-1": 1}),
        ),
    ):
        response = client.get("/po/backlog")

    assert response.status_code == 200
    assert [item["identifier"] for item in response.json()["items"]] == [
        "COM-2",
        "COM-1",
        "COM-3",
    ]
    assert [item["sort_order"] for item in response.json()["items"]] == [0, 1, None]


def test_reorder_story_persists_and_returns_new_index():
    items = [
        {"identifier": "COM-1", "title": "One"},
        {"identifier": "COM-2", "title": "Two"},
        {"identifier": "COM-3", "title": "Three"},
    ]
    mock_put = AsyncMock()
    with (
        patch.object(po, "get_backlog", new=AsyncMock(return_value=items)),
        patch.object(po, "get_story_order", new=AsyncMock(return_value={})),
        patch.object(po, "put_item", new=mock_put),
    ):
        result = asyncio.run(reorder_story("COM-3", "COM-1"))

    assert result == {"identifier": "COM-3", "sort_order": 0}
    mock_put.assert_awaited_once()
    assert mock_put.await_args is not None
    assert mock_put.await_args.args == ("po", "story-order")
    assert mock_put.await_args.kwargs["ids"] == ["COM-3", "COM-1", "COM-2"]


def test_reorder_story_raises_when_identifier_not_in_backlog():
    with (
        patch.object(po, "get_backlog", new=AsyncMock(return_value=[])),
        patch.object(po, "get_story_order", new=AsyncMock(return_value={})),
    ):
        try:
            asyncio.run(reorder_story("COM-404"))
        except UpstreamError as exc:
            assert str(exc) == "story COM-404 not found in backlog"
        else:
            raise AssertionError("expected UpstreamError")


def test_reorder_story_raises_when_target_not_in_backlog():
    items = [
        {"identifier": "COM-1", "title": "One"},
    ]
    with (
        patch.object(po, "get_backlog", new=AsyncMock(return_value=items)),
        patch.object(po, "get_story_order", new=AsyncMock(return_value={})),
    ):
        try:
            asyncio.run(reorder_story("COM-1", "COM-404"))
        except UpstreamError as exc:
            assert str(exc) == "target story COM-404 not found in backlog"
        else:
            raise AssertionError("expected UpstreamError")


def test_reorder_story_appends_when_before_is_none():
    items = [
        {"identifier": "COM-1", "title": "One"},
        {"identifier": "COM-2", "title": "Two"},
    ]
    mock_put = AsyncMock()
    with (
        patch.object(po, "get_backlog", new=AsyncMock(return_value=items)),
        patch.object(po, "get_story_order", new=AsyncMock(return_value={})),
        patch.object(po, "put_item", new=mock_put),
    ):
        result = asyncio.run(reorder_story("COM-1"))

    assert result == {"identifier": "COM-1", "sort_order": 1}
    assert mock_put.await_args is not None
    assert mock_put.await_args.kwargs["ids"] == ["COM-2", "COM-1"]


def test_get_story_order_parses_json_string():
    item = {"ids": '["COM-2", "COM-1"]'}
    with patch.object(po, "get_item", new=AsyncMock(return_value=item)):
        assert asyncio.run(get_story_order()) == {"COM-2": 0, "COM-1": 1}


def test_get_story_order_fails_soft_on_upstream_error():
    with patch.object(po, "get_item", new=AsyncMock(side_effect=UpstreamError("boom"))):
        assert asyncio.run(get_story_order()) == {}
