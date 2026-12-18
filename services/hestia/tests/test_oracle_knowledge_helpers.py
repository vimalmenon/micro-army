import asyncio
import logging
from datetime import datetime
from unittest.mock import AsyncMock, patch

import oracle


def test_knowledge_app_constant():
    assert oracle.KNOWLEDGE_APP == "oracle-knowledge"
    assert oracle.KNOWLEDGE_ID == "current"


def test_build_knowledge_item_persists_with_iso_timestamps_and_logs_info(caplog):
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(oracle, "get_item", new=get_item),
        patch.object(oracle, "put_item", new=put_item),
        caplog.at_level(logging.INFO, logger=oracle.__name__),
    ):
        item = asyncio.run(
            oracle.build_knowledge_item(
                {
                    "id": "K-1",
                    "title": "Runbook",
                    "content": "Steps",
                    "tags": ["ops"],
                    "metadata": {"source": "hub"},
                }
            )
        )

    get_item.assert_awaited_once_with("oracle-knowledge", "K-1")
    put_item.assert_awaited_once()
    assert put_item.await_args.args[:2] == ("oracle-knowledge", "K-1")
    assert put_item.await_args.kwargs["title"] == "Runbook"
    assert put_item.await_args.kwargs["content"] == "Steps"
    assert item["app"] == "oracle-knowledge"
    assert item["id"] == "K-1"
    datetime.fromisoformat(item["created_at"])
    datetime.fromisoformat(item["updated_at"])
    assert item["created_at"].endswith("+00:00")
    assert item["updated_at"].endswith("+00:00")
    assert any(
        r.name == oracle.__name__ and r.levelno == logging.INFO for r in caplog.records
    )


def test_build_knowledge_item_preserves_created_at_on_update():
    get_item = AsyncMock(
        return_value={"id": "K-1", "created_at": "2026-01-01T00:00:00+00:00"}
    )
    put_item = AsyncMock(return_value={"ok": True})

    with patch.object(oracle, "get_item", new=get_item), patch.object(
        oracle, "put_item", new=put_item
    ):
        item = asyncio.run(oracle.build_knowledge_item({"id": "K-1", "title": "New"}))

    assert item["created_at"] == "2026-01-01T00:00:00+00:00"
    assert item["updated_at"] != item["created_at"]


def test_list_knowledge_items_returns_stored_items():
    query_items = AsyncMock(
        return_value=[
            {
                "app": "oracle-knowledge",
                "id": "K-1",
                "title": "Runbook",
                "content": "x",
            },
            {"app": "oracle-knowledge", "id": "K-2", "title": "Guide", "content": "y"},
        ]
    )

    with patch.object(oracle, "query_items", new=query_items):
        items = asyncio.run(oracle.list_knowledge_items())

    query_items.assert_awaited_once_with("oracle-knowledge")
    assert [item["id"] for item in items] == ["K-1", "K-2"]
    assert all("app" not in item for item in items)


def test_knowledge_helpers_fail_soft_on_clio_errors(caplog):
    put_item = AsyncMock(side_effect=RuntimeError("clio put down"))
    query_items = AsyncMock(side_effect=RuntimeError("clio query down"))

    with (
        patch.object(oracle, "get_item", new=AsyncMock(return_value=None)),
        patch.object(oracle, "put_item", new=put_item),
        patch.object(oracle, "query_items", new=query_items),
        caplog.at_level(logging.ERROR, logger=oracle.__name__),
    ):
        built = asyncio.run(oracle.build_knowledge_item({"id": "K-1", "title": "x"}))
        listed = asyncio.run(oracle.list_knowledge_items())

    assert built == {}
    assert listed == []
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any("clio put down" in message for message in errors)
    assert any("clio query down" in message for message in errors)
