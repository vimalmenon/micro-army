import asyncio
import logging
from datetime import date
from unittest.mock import AsyncMock

import pytest

import main


def test_update_existing_retro_story_raises_on_upstream_put_failure(monkeypatch):
    existing = {
        "id": "COM-777",
        "title": "Retro — 2026-12-18",
        "labels": [main.RETRO_LABEL],
        "description": "old",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    put_item = AsyncMock(side_effect=RuntimeError("clio update down"))
    monkeypatch.setattr(main.clio_client, "put_item", put_item)

    with pytest.raises(RuntimeError, match="clio update down"):
        asyncio.run(
            main.update_existing_retro_story(
                existing,
                "2026-12-18",
                "Retro — 2026-12-18",
                "new description",
                "2026-12-18T10:00:00+00:00",
            )
        )

    assert put_item.await_count == 1
    assert put_item.await_args.args[:2] == (main.RETRO_APP, "COM-777")


def test_daily_retro_degrades_gracefully_when_update_upstream_fails(
    monkeypatch, caplog
):
    day = date.today().isoformat()
    title = f"Retro — {day}"
    existing = {
        "id": "COM-777",
        "title": title,
        "labels": [main.RETRO_LABEL],
        "description": "old",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    monkeypatch.setattr(
        main.clio_client, "query_items", AsyncMock(return_value=[existing])
    )
    monkeypatch.setattr(
        main.clio_client,
        "put_item",
        AsyncMock(side_effect=RuntimeError("clio update down")),
    )
    add_comment = AsyncMock()
    monkeypatch.setattr(main.clio_client, "add_comment", add_comment)

    with caplog.at_level(logging.ERROR, logger="main"):
        result = asyncio.run(main.daily_retro("second description"))

    assert result["action"] == "update_failed"
    assert result["error"] == "clio update down"
    assert result["description"] == "second description"
    assert add_comment.await_count == 0
    assert any(
        "retro story update failed" in record.getMessage() for record in caplog.records
    )


def test_daily_retro_degrades_gracefully_when_lookup_upstream_fails(
    monkeypatch, caplog
):
    monkeypatch.setattr(
        main.clio_client,
        "query_items",
        AsyncMock(side_effect=RuntimeError("clio query down")),
    )
    put_item = AsyncMock(return_value={"id": "retro"})
    monkeypatch.setattr(main.clio_client, "put_item", put_item)
    add_comment = AsyncMock()
    monkeypatch.setattr(main.clio_client, "add_comment", add_comment)

    with caplog.at_level(logging.ERROR, logger="main"):
        result = asyncio.run(main.daily_retro("fresh"))

    assert result["action"] == "created"
    assert put_item.await_count == 1
    assert add_comment.await_count == 0
    assert any(
        "failed to query daily retro story from Clio KV" in record.getMessage()
        for record in caplog.records
    )
