import asyncio
import logging
from datetime import date
from unittest.mock import AsyncMock

import httpx
import pytest

import clio_client
from main import RETRO_APP


def test_rerun_posts_comment_to_existing_story_comment_endpoint(client, mock_clio):
    day = date.today().isoformat()
    first = client.post("/api/v1/retro/daily", params={"description": "first run"})
    assert first.status_code == 200, first.text
    identifier = first.json()["id"]
    assert first.json()["action"] == "created"
    assert mock_clio.comments == []

    second = client.post("/api/v1/retro/daily", params={"description": "second run"})
    assert second.status_code == 200, second.text
    assert second.json()["action"] == "updated"
    assert second.json()["id"] == identifier

    retro_items = [
        item for (app, _), item in mock_clio.store.items() if app == RETRO_APP
    ]
    assert len(retro_items) == 1
    assert len(mock_clio.comments) == 1
    comment = mock_clio.comments[0]
    assert comment["app"] == RETRO_APP
    assert comment["id"] == identifier
    assert comment["body"] == f"Retro updated for {day}"
    assert (
        comment["url"]
        .rstrip("/")
        .endswith(f"/vimal/item/{RETRO_APP}/{identifier}/comments")
    )


def test_comment_post_failure_is_fail_soft(client, mock_clio, monkeypatch, caplog):
    monkeypatch.setattr(
        clio_client,
        "add_comment",
        AsyncMock(side_effect=RuntimeError("comment endpoint down")),
    )
    client.post("/api/v1/retro/daily", params={"description": "first run"})
    with caplog.at_level(logging.ERROR, logger="main"):
        second = client.post(
            "/api/v1/retro/daily", params={"description": "second run"}
        )
    assert second.status_code == 200, second.text
    assert second.json()["action"] == "updated"
    assert second.json()["description"] == "second run"
    retro_items = [
        item for (app, _), item in mock_clio.store.items() if app == RETRO_APP
    ]
    assert len(retro_items) == 1
    assert any(
        "retro story comment failed" in record.getMessage() for record in caplog.records
    )


def test_clio_add_comment_non_2xx_raises(monkeypatch):
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    real_async_client = httpx.AsyncClient

    def make_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(clio_client.httpx, "AsyncClient", make_client)
    with pytest.raises(RuntimeError, match="clio add comment returned 503"):
        asyncio.run(clio_client.add_comment("retro", "retro-2026-12-18", "body"))
