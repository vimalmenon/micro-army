import asyncio
import logging
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import clio_client
import httpx
import main
import models
import pytest


def test_persist_backlog_snapshot_posts_keyed_item_and_logs_info(caplog):
    caplog.set_level(logging.INFO, logger="main")
    backlog = [{"identifier": "COM-1"}, {"identifier": "COM-2"}]
    with patch.object(
        main,
        "put_item",
        new=AsyncMock(return_value={"app": "po", "id": "focus-first-backlog"}),
    ) as put:
        assert asyncio.run(main.persist_backlog_snapshot(backlog)) is True

    put.assert_awaited_once()
    assert put.await_args.args == ("po", "focus-first-backlog")
    assert put.await_args.kwargs["backlog"] == backlog
    for key in ("created_at", "updated_at"):
        assert datetime.fromisoformat(put.await_args.kwargs[key]).tzinfo == timezone.utc
    assert any(
        record.levelno == logging.INFO
        and "persisted backlog snapshot to Clio KV" in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("as_keyword", [False, True])
def test_persist_backlog_snapshot_accepts_item_dict_and_kwarg(as_keyword):
    item = models.build_backlog_snapshot_item(
        [{"identifier": "COM-9"}],
        app="custom-app",
        id="custom-snapshot",
        metadata={"focus": "delivery"},
    )
    with patch.object(main, "put_item", new_callable=AsyncMock) as put:
        result = asyncio.run(
            main.persist_backlog_snapshot(item=item)
            if as_keyword
            else main.persist_backlog_snapshot(item)
        )

    assert result is True
    put.assert_awaited_once_with(
        "custom-app",
        "custom-snapshot",
        focus="delivery",
        backlog=[{"identifier": "COM-9"}],
        created_at=item["created_at"],
        updated_at=item["updated_at"],
    )


def test_persist_backlog_snapshot_logs_error_and_returns_false_on_kv_failure(caplog):
    caplog.set_level(logging.ERROR, logger="main")
    with patch.object(
        main, "put_item", new=AsyncMock(side_effect=RuntimeError("kv down"))
    ):
        assert asyncio.run(main.persist_backlog_snapshot([])) is False

    assert any(
        record.levelno == logging.ERROR
        and "failed to persist backlog snapshot" in record.getMessage()
        and "kv down" in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("write_fails", [False, True])
def test_refresh_backlog_snapshot_returns_data_and_logs_write_outcome(
    caplog, write_fails
):
    caplog.set_level(logging.INFO, logger="main")
    data = {
        "items": [{"identifier": "COM-3"}, {"identifier": "COM-1"}],
        "total": 2,
        "next_cursor": None,
    }
    put = AsyncMock(
        return_value={"ok": True},
        side_effect=RuntimeError("boom") if write_fails else None,
    )
    with (
        patch.object(main.service, "list_issues", return_value=data) as list_issues,
        patch.object(main, "put_item", new=put),
    ):
        assert asyncio.run(main.refresh_backlog_snapshot()) == data

    list_issues.assert_called_once_with(limit=250)
    put.assert_awaited_once()
    assert put.await_args.args == ("po", "focus-first-backlog")
    assert put.await_args.kwargs["backlog"] == data["items"]
    level, message = (
        (logging.ERROR, "failed to persist backlog snapshot")
        if write_fails
        else (logging.INFO, "persisted backlog snapshot")
    )
    assert any(
        record.levelno == level and message in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize(
    ("status_code", "error"),
    [(200, None), (500, "clio put item returned 500"), (None, "clio put item failed")],
)
def test_clio_client_put_item_posts_expected_payload_and_handles_errors(
    monkeypatch, status_code, error
):
    item = {"app": "po", "id": "x", "backlog": []}
    stored_item = {**item, "stored": True}
    post = AsyncMock()
    if status_code is None:
        post.side_effect = httpx.ConnectError("offline")
    else:
        post.return_value = httpx.Response(status_code, json={"item": stored_item})

    class FakeClient:
        def __init__(self, *, timeout):
            assert timeout == 10.0
            self.post = post

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

    monkeypatch.setattr(clio_client.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(clio_client.settings, "clio_svc_url", "http://clio/")
    headers = {"X-Correlation-ID": "test-id"}
    monkeypatch.setattr(clio_client, "correlation_headers", lambda: headers)
    if error is None:
        assert asyncio.run(clio_client.put_item("po", "x", backlog=[])) == stored_item
    else:
        with pytest.raises(RuntimeError, match=f"^{error}$") as exc:
            asyncio.run(clio_client.put_item("po", "x", backlog=[]))
        if status_code is None:
            assert exc.value.__cause__ is post.side_effect

    post.assert_awaited_once_with("http://clio/vimal/item", json=item, headers=headers)


def test_main_put_item_delegates_to_clio_client():
    item = {"app": "po", "id": "x", "backlog": []}
    with patch.object(
        main.clio_client, "put_item", new=AsyncMock(return_value=item)
    ) as put:
        assert asyncio.run(main.put_item("po", "x", backlog=[])) == item

    put.assert_awaited_once_with("po", "x", backlog=[])
