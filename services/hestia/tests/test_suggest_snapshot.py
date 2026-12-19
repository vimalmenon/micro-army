import asyncio
import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
import sophia_routes
import suggest_snapshot
from sophia_routes import _read_suggest_snapshot_backlog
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
        patch("po.suggest_next", new=AsyncMock(return_value=suggest)) as suggest_mock,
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

    suggest_mock.assert_awaited_once_with(limit=20)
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
            },
            {"identifier": "COM-2", "title": "Two", "analysis_truncated": True},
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
    assert [story["analysis_truncated"] for story in body["backlog"]] == [False, True]
    mock_suggest.assert_not_called()


def test_suggest_next_snapshot_with_null_text(client):
    snapshot = {
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "recommendation": None,
        "pick_reason": None,
    }
    with patch(
        "sophia_routes.load_suggest_snapshot",
        new=AsyncMock(return_value=snapshot),
    ):
        response = client.post("/po/suggest-next")

    assert response.status_code == 200
    body = response.json()
    assert body["recommendation"] == ""
    assert body["pick_reason"] == ""
    assert body["stale"] is False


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


@pytest.fixture(params=[20, 25])
def ordered_suggest_snapshot(request):
    computed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "computed_at": computed_at,
        "backlog": [
            {
                "identifier": f"COM-{index}",
                "title": f"Story {index}",
                "created_at": computed_at,
                "updated_at": None,
            }
            for index in range(request.param, 0, -1)
        ],
    }


def test_suggest_next_preserves_first_20_persisted_stories(
    client, ordered_suggest_snapshot
):
    with patch(
        "sophia_routes.load_suggest_snapshot",
        new=AsyncMock(return_value=ordered_suggest_snapshot),
    ):
        response = client.post("/po/suggest-next")

    assert response.status_code == 200
    assert [item["identifier"] for item in response.json()["backlog"]] == [
        item["identifier"] for item in ordered_suggest_snapshot["backlog"][:20]
    ]


def test_read_suggest_snapshot_backlog_preserves_order(ordered_suggest_snapshot):
    items = _read_suggest_snapshot_backlog(ordered_suggest_snapshot)
    assert [item.identifier for item in items] == [
        item["identifier"] for item in ordered_suggest_snapshot["backlog"][:20]
    ]


_VALID_STORY = {"identifier": "COM-1", "title": "T"}


@pytest.fixture(
    params=[
        pytest.param(None, id="missing"),
        pytest.param([], id="non-dict"),
        pytest.param({"backlog": "not-a-list"}, id="string-backlog"),
        pytest.param({"backlog": _VALID_STORY}, id="dict-backlog"),
        pytest.param({"backlog": [None]}, id="null-item"),
        pytest.param({"backlog": [_VALID_STORY, None]}, id="null-item-after-valid"),
        pytest.param({"backlog": ["COM-1"]}, id="string-item"),
        pytest.param({"backlog": [123]}, id="integer-item"),
        pytest.param({"backlog": [{"identifier": "COM-1"}]}, id="missing-title"),
        pytest.param({"backlog": [{"title": "T"}]}, id="missing-identifier"),
        pytest.param({"backlog": [{}]}, id="empty-item"),
        pytest.param(
            {"backlog": [{**_VALID_STORY, "created_at": "not-a-date"}]},
            id="invalid-item-timestamp",
        ),
        pytest.param(
            {"backlog": [{**_VALID_STORY, "created_at": 123}]},
            id="non-string-item-timestamp",
        ),
        pytest.param(
            {"backlog": [{**_VALID_STORY, "timestamp": " "}]},
            id="blank-item-timestamp",
        ),
        pytest.param(
            {"computed_at": "not-a-date", "backlog": [_VALID_STORY]},
            id="invalid-computed-at",
        ),
        pytest.param(
            {"timestamp": "not-a-date", "backlog": [_VALID_STORY]},
            id="invalid-top-level-timestamp",
        ),
        pytest.param(
            {"backlog": [{**_VALID_STORY, "agent": "bogus"}]}, id="invalid-agent"
        ),
        pytest.param(
            {"backlog": [{**_VALID_STORY, "priority": "high"}]}, id="invalid-priority"
        ),
    ],
)
def invalid_suggest_snapshot(request):
    return request.param


def test_read_suggest_snapshot_backlog_fails_soft(invalid_suggest_snapshot):
    assert _read_suggest_snapshot_backlog(invalid_suggest_snapshot) == []


def test_suggest_next_invalid_snapshot_fails_soft(client, invalid_suggest_snapshot):
    with patch(
        "sophia_routes.load_suggest_snapshot",
        new=AsyncMock(return_value=invalid_suggest_snapshot),
    ):
        response = client.post("/po/suggest-next")

    assert response.status_code == 200
    assert response.json()["backlog"] == []


def test_suggest_next_invalid_response_metadata_fails_soft(client):
    snapshot = {"total_available": "invalid", "backlog": [_VALID_STORY]}
    with patch(
        "sophia_routes.load_suggest_snapshot",
        new=AsyncMock(return_value=snapshot),
    ):
        response = client.post("/po/suggest-next")

    assert response.status_code == 200
    assert response.json()["backlog"] == []


def test_suggest_next_load_failure_fails_soft(client):
    with patch(
        "sophia_routes.load_suggest_snapshot",
        new=AsyncMock(side_effect=RuntimeError("clio down")),
    ):
        response = client.post("/po/suggest-next")

    assert response.status_code == 200
    assert response.json()["backlog"] == []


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


@pytest.mark.parametrize(
    "snapshot",
    [
        ["not", "a", "dict"],
        {"items": "not-a-list"},
        {"items": [None]},
        {"items": [{}]},
        {"items": [{**_VALID_STORY, "state": "In Progress", "priority": "bad"}]},
        {"items": [], "computed_at": "not-a-date"},
        {"items": [], "computed_at": 123},
        {"items": [], "computed_at": " "},
    ],
)
def test_in_progress_malformed_snapshot_returns_empty_items(client, snapshot):
    with patch(
        "sophia_routes.load_in_progress_snapshot",
        new=AsyncMock(return_value=snapshot),
    ):
        response = client.get("/po/in-progress")

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["computed_at"] is None
    assert body["stale"] is True


def test_in_progress_snapshot_load_failure_fails_soft(client, caplog):
    with (
        caplog.at_level(logging.WARNING, logger="sophia_routes"),
        patch(
            "sophia_routes.load_in_progress_snapshot",
            new=AsyncMock(side_effect=RuntimeError("clio down")),
        ),
    ):
        response = client.get("/po/in-progress")

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["computed_at"] is None
    assert body["stale"] is True
    assert any(
        record.name == "sophia_routes"
        and record.levelno == logging.WARNING
        and "clio down" in record.getMessage()
        for record in caplog.records
    )


def test_read_in_progress_snapshot_items_preserves_valid_items():
    item = {
        **_VALID_STORY,
        "state": "In Progress",
        "priority": 2,
        "parent": None,
        "url": "http://x",
        "agent": "homelab",
        "started_at": None,
        "grooming_started_at": None,
        "grooming_completed_at": None,
    }
    items = sophia_routes._read_in_progress_snapshot_items(
        {"items": [item], "computed_at": "2026-01-01T00:00:00Z"}
    )
    assert [parsed.model_dump() for parsed in items] == [item]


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


@pytest.fixture(autouse=True)
def _reset_in_progress_refresh_state():
    suggest_snapshot._last_in_progress_refresh_at = None
    yield
    suggest_snapshot._last_in_progress_refresh_at = None


def test_refresh_in_progress_snapshot_no_llm():
    captured = []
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
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch(
            "suggest_snapshot.save_in_progress_snapshot",
            new=capture_in_progress,
        ),
    ):
        with (
            patch("po.suggest_next", new=AsyncMock()) as mock_suggest_next,
            patch("po.analysis_for_story", new=AsyncMock()) as mock_analysis,
            patch("po.oracle_focus", new=AsyncMock()) as mock_focus,
            patch("po.generate_text", new=AsyncMock()) as mock_generate,
        ):
            summary = asyncio.run(suggest_snapshot.refresh_in_progress_snapshot())

    assert summary["count"] == 2
    assert [item["identifier"] for item in captured] == ["COM-2", "COM-1"]
    assert captured[0]["agent"] == "homelab"
    assert captured[1]["agent"] == "macbook"
    mock_suggest_next.assert_not_called()
    mock_analysis.assert_not_called()
    mock_focus.assert_not_called()
    mock_generate.assert_not_called()


def test_internal_in_progress_refresh_returns_summary(client, headers):
    summary = {"computed_at": "x", "count": 2, "debounced": False}

    with patch(
        "src.main.refresh_in_progress_snapshot",
        new=AsyncMock(return_value=summary),
    ):
        response = client.post(
            "/api/v1/internal/in-progress-refresh",
            headers=headers,
        )

    assert response.status_code == 200
    assert response.json() == summary


def test_internal_in_progress_refresh_requires_api_key(client):
    response = client.post("/api/v1/internal/in-progress-refresh")
    assert response.status_code == 401


def test_in_progress_refresh_debounce():
    calls = 0

    async def get_backlog():
        nonlocal calls
        calls += 1
        return []

    with (
        patch("po.get_backlog", new=get_backlog),
        patch(
            "suggest_snapshot.save_in_progress_snapshot",
            new=AsyncMock(return_value={}),
        ),
    ):
        asyncio.run(suggest_snapshot.refresh_in_progress_snapshot())
        second = asyncio.run(suggest_snapshot.refresh_in_progress_snapshot())

    assert calls == 1
    assert second["debounced"] is True


def test_in_progress_refresh_fail_soft():
    async def fail_get_backlog():
        raise RuntimeError("boom")

    with patch("po.get_backlog", new=fail_get_backlog):
        result = asyncio.run(suggest_snapshot.refresh_in_progress_snapshot())

    assert isinstance(result, dict)
    assert "error" in result


def test_internal_in_progress_refresh_fail_soft_200(client, headers):
    with patch(
        "src.main.refresh_in_progress_snapshot",
        new=AsyncMock(return_value={"error": "boom"}),
    ):
        response = client.post(
            "/api/v1/internal/in-progress-refresh",
            headers=headers,
        )

    assert response.status_code == 200
