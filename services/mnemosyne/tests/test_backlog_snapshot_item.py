import inspect
from datetime import datetime, timezone

import models


def test_build_backlog_snapshot_item_has_app_id_key_and_preserves_order():
    backlog = [
        {"identifier": "COM-3"},
        {"identifier": "COM-1"},
        {"identifier": "COM-2"},
    ]

    item = models.build_backlog_snapshot_item(backlog)

    assert item["app"] == models.BACKLOG_SNAPSHOT_APP == "po"
    assert item["id"] == models.BACKLOG_SNAPSHOT_ID
    assert isinstance(item["id"], str) and item["id"]
    assert {"app", "id", "backlog", "created_at", "updated_at"}.issubset(item)
    assert item["backlog"] == backlog


def test_build_backlog_snapshot_item_timestamps_are_utc_iso():
    item = models.build_backlog_snapshot_item([])

    for key in ("created_at", "updated_at"):
        parsed = datetime.fromisoformat(item[key])
        assert parsed.tzinfo is not None
        assert parsed.utcoffset() == timezone.utc.utcoffset(parsed)
        assert parsed.tzinfo == timezone.utc
    assert item["created_at"] == item["updated_at"]


def test_build_backlog_snapshot_item_preserves_created_at_and_accepts_overrides():
    original = "2026-12-18T09:00:00+00:00"

    item = models.build_backlog_snapshot_item(
        [],
        app="hestia",
        id="custom-id",
        created_at=original,
        metadata={"focus": "delivery", "app": "ignored", "id": "ignored"},
    )

    assert item["app"] == "hestia"
    assert item["id"] == "custom-id"
    assert item["created_at"] == original
    assert item["focus"] == "delivery"
    assert datetime.fromisoformat(item["updated_at"]).tzinfo == timezone.utc


def test_build_backlog_snapshot_item_is_module_level_helper():
    assert inspect.isfunction(models.build_backlog_snapshot_item)
    assert models.build_backlog_snapshot_item.__module__ == "models"
