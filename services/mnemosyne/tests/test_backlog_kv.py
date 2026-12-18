import asyncio
import logging
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import main
import models
import pytest


def test_build_backlog_snapshot_item_has_app_id_and_iso_timestamps():
    item = models.build_backlog_snapshot_item([{"identifier": "COM-1"}])

    assert item["app"] == models.BACKLOG_SNAPSHOT_APP
    assert item["id"] == models.BACKLOG_SNAPSHOT_ID
    assert item["backlog"] == [{"identifier": "COM-1"}]
    for key in ("created_at", "updated_at"):
        parsed = datetime.fromisoformat(item[key])
        assert parsed.tzinfo == timezone.utc


def test_persist_backlog_snapshot_keys_by_app_id_emits_logger_info_and_iso_timestamps(
    caplog,
):
    backlog = [{"identifier": "COM-1"}, {"identifier": "COM-2"}]
    client = AsyncMock(return_value={"ok": True})

    with patch.object(main, "put_item", new=client):
        with caplog.at_level(logging.INFO, logger="main"):
            result = asyncio.run(main.persist_backlog_snapshot(backlog))

    assert result == {"ok": True}
    client.assert_awaited_once()
    args, kwargs = client.await_args
    assert args == (models.BACKLOG_SNAPSHOT_APP, models.BACKLOG_SNAPSHOT_ID)
    assert kwargs["backlog"] == backlog
    for key in ("created_at", "updated_at"):
        parsed = datetime.fromisoformat(kwargs[key])
        assert parsed.tzinfo == timezone.utc
    assert any(
        record.levelno == logging.INFO
        and "persisted backlog snapshot with 2 items" in record.getMessage()
        for record in caplog.records
    )


def test_refresh_backlog_snapshot_returns_normally_when_put_item_raises(caplog):
    backlog = [{"identifier": "COM-9"}]
    client = AsyncMock(side_effect=RuntimeError("kv down"))

    with patch.object(main, "put_item", new=client):
        with caplog.at_level(logging.INFO, logger="main"):
            result = asyncio.run(main.refresh_backlog_snapshot(backlog))

    assert result == backlog
    assert client.await_count == 1
    assert any(
        record.levelno == logging.ERROR
        and "failed to persist backlog snapshot" in record.getMessage()
        and "kv down" in record.getMessage()
        for record in caplog.records
    )


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def test_put_item_posts_kv_item_and_raises_on_non_200():
    captured: list[dict] = []

    class FakeClient:
        def __init__(self, response):
            self.response = response

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers):
            captured.append({"url": url, "json": json, "headers": headers})
            return self.response

    payload = {
        "app": "po",
        "id": "focus-first-backlog",
        "backlog": [{"identifier": "COM-1"}],
        "created_at": "2026-12-18T09:00:00+00:00",
        "updated_at": "2026-12-18T09:00:00+00:00",
    }
    ok = FakeClient(_FakeResponse(200, {"item": payload}))
    with patch.object(main.httpx, "AsyncClient", return_value=ok):
        result = asyncio.run(
            main.put_item(
                "po",
                "focus-first-backlog",
                backlog=[{"identifier": "COM-1"}],
                created_at="2026-12-18T09:00:00+00:00",
                updated_at="2026-12-18T09:00:00+00:00",
            )
        )

    assert result["app"] == "po"
    assert result["id"] == "focus-first-backlog"
    assert result["backlog"] == [{"identifier": "COM-1"}]
    assert captured[0]["url"].endswith("/vimal/item")
    assert captured[0]["json"]["app"] == "po"

    failure = FakeClient(_FakeResponse(503, {}))
    with patch.object(main.httpx, "AsyncClient", return_value=failure):
        with pytest.raises(RuntimeError, match="clio put item returned 503"):
            asyncio.run(main.put_item("po", "x"))
