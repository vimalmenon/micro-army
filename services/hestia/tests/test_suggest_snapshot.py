import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

import suggest_snapshot
from suggest_snapshot import (
    is_stale,
    load_in_progress_snapshot,
    load_suggest_snapshot,
    refresh_snapshots,
    save_in_progress_snapshot,
    save_suggest_snapshot,
)


@pytest.fixture(autouse=True)
def _set_internal_api_key(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "api_key", "test-api-key")


def test_is_stale_missing():
    assert is_stale(None) is True


def test_is_stale_fresh():
    assert is_stale(datetime.now(timezone.utc).isoformat()) is False


def test_is_stale_old():
    timestamp = (datetime.now(timezone.utc) - timedelta(minutes=130)).isoformat()
    assert is_stale(timestamp) is True


def test_is_stale_invalid():
    assert is_stale("not-a-date") is True


def test_suggest_snapshot_round_trip():
    store = {}

    async def fake_put_item(app, item_id, **values):
        store[(app, item_id)] = values
        return values

    async def fake_get_item(app, item_id):
        return store.get((app, item_id))

    result = {
        "recommendation": "Pick COM-1 next",
        "backlog": [
            {
                "identifier": "COM-1",
                "title": "T",
                "priority": 2,
                "epic": None,
                "agent": None,
            }
        ],
        "oracle_focus": "f",
        "focus_mapped": True,
    }

    with (
        patch("suggest_snapshot.put_item", new=fake_put_item),
        patch("suggest_snapshot.get_item", new=fake_get_item),
    ):
        asyncio.run(save_suggest_snapshot(result))
        loaded = asyncio.run(load_suggest_snapshot())

    assert loaded["recommendation"] == result["recommendation"]
    assert loaded["backlog"][0]["identifier"] == "COM-1"
    assert loaded["computed_at"] is not None
    assert loaded["schema_version"] == 1


def test_in_progress_snapshot_round_trip():
    store = {}

    async def fake_put_item(app, item_id, **values):
        store[(app, item_id)] = values
        return values

    async def fake_get_item(app, item_id):
        return store.get((app, item_id))

    items = [
        {"identifier": "COM-1", "title": "One"},
        {"identifier": "COM-2", "title": "Two"},
    ]

    with (
        patch("suggest_snapshot.put_item", new=fake_put_item),
        patch("suggest_snapshot.get_item", new=fake_get_item),
    ):
        asyncio.run(save_in_progress_snapshot(items))
        loaded = asyncio.run(load_in_progress_snapshot())

    assert loaded["items"] == items
    assert loaded["computed_at"] is not None
    assert loaded["schema_version"] == 1


def test_save_suggest_snapshot_fail_soft():
    async def fail_put_item(*args, **kwargs):
        raise RuntimeError("boom")

    with patch("suggest_snapshot.put_item", new=fail_put_item):
        assert asyncio.run(save_suggest_snapshot({})) is None


def test_load_suggest_snapshot_fail_soft():
    async def fail_get_item(*args, **kwargs):
        raise RuntimeError("boom")

    with patch("suggest_snapshot.get_item", new=fail_get_item):
        assert asyncio.run(load_suggest_snapshot()) is None


def test_refresh_snapshots():
    captured = []
    suggest = {
        "recommendation": "Pick COM-1 next",
        "backlog": [{"identifier": "COM-1"}],
    }
    backlog = [
        {
            "identifier": "COM-2",
            "state": "In Progress",
            "priority": 2,
            "finished_by_agent": "homelab",
            "picked_by_agent": None,
        },
        {"identifier": "COM-3", "state": "Done", "priority": 1},
        {
            "identifier": "COM-1",
            "state": "In Progress",
            "priority": None,
            "finished_by_agent": None,
            "picked_by_agent": "macbook",
        },
    ]

    async def capture_in_progress(items):
        captured.extend(items)

    with (
        patch("po.suggest_next", new=AsyncMock(return_value=suggest)),
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch(
            "suggest_snapshot.save_suggest_snapshot",
            new=AsyncMock(return_value={}),
        ),
        patch(
            "suggest_snapshot.save_in_progress_snapshot",
            new=capture_in_progress,
        ),
    ):
        summary = asyncio.run(refresh_snapshots())

    assert summary["count"] == 1
    assert [item["identifier"] for item in captured] == ["COM-2", "COM-1"]
    assert captured[0]["agent"] == "homelab"
    assert captured[1]["agent"] == "macbook"


def test_suggest_next_read_only(client):
    computed_at = datetime.now(timezone.utc).isoformat()
    snapshot = {
        "recommendation": "Pick COM-1 next",
        "backlog": [
            {
                "identifier": "COM-1",
                "title": "T",
                "priority": 2,
                "epic": None,
                "agent": None,
            }
        ],
        "focus_mapped": True,
        "computed_at": computed_at,
    }

    with (
        patch(
            "sophia_routes.load_suggest_snapshot",
            new=AsyncMock(return_value=snapshot),
        ),
        patch("po.suggest_next", new=AsyncMock()) as mock_suggest,
    ):
        response = client.post("/po/suggest-next")

    assert response.status_code == 200
    body = response.json()
    assert body["recommendation"] == snapshot["recommendation"]
    assert body["stale"] is False
    assert body["computed_at"] == computed_at
    mock_suggest.assert_not_called()


def test_suggest_next_missing_snapshot(client):
    with patch(
        "sophia_routes.load_suggest_snapshot",
        new=AsyncMock(return_value=None),
    ):
        response = client.post("/po/suggest-next")

    assert response.status_code == 200
    body = response.json()
    assert body["recommendation"] == ""
    assert body["backlog"] == []
    assert body["computed_at"] is None
    assert body["stale"] is True


def test_in_progress_missing_snapshot(client):
    with patch(
        "sophia_routes.load_in_progress_snapshot",
        new=AsyncMock(return_value=None),
    ):
        response = client.get("/po/in-progress")

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["computed_at"] is None
    assert body["stale"] is True


def test_in_progress_returns_items(client):
    computed_at = datetime.now(timezone.utc).isoformat()
    snapshot = {
        "items": [
            {
                "identifier": "COM-1",
                "title": "T",
                "state": "In Progress",
                "priority": 2,
                "parent": None,
                "url": "http://x",
                "agent": "homelab",
                "started_at": None,
            }
        ],
        "computed_at": computed_at,
    }

    with patch(
        "sophia_routes.load_in_progress_snapshot",
        new=AsyncMock(return_value=snapshot),
    ):
        response = client.get("/po/in-progress")

    assert response.status_code == 200
    body = response.json()
    assert body["items"][0]["identifier"] == "COM-1"
    assert body["stale"] is False


def test_internal_refresh_returns_summary(client, headers):
    summary = {"computed_at": "x", "count": 3}

    with patch(
        "src.main.refresh_snapshots",
        new=AsyncMock(return_value=summary),
    ):
        response = client.post(
            "/api/v1/internal/suggest-next-refresh",
            headers=headers,
        )

    assert response.status_code == 200
    assert response.json() == summary


def test_internal_refresh_requires_api_key(client):
    response = client.post("/api/v1/internal/suggest-next-refresh")
    assert response.status_code == 401


def test_internal_refresh_error_502(client, headers):
    with patch(
        "src.main.refresh_snapshots",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        response = client.post(
            "/api/v1/internal/suggest-next-refresh",
            headers=headers,
        )

    assert response.status_code == 502
