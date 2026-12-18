import asyncio
import copy
import inspect
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import main
import models


def test_update_video_uses_iso_helper_for_updated_at_and_preserves_created_at_verbatim():
    existing = {
        "app": "youtube",
        "id": "test-video",
        "title": "Old",
        "description": "",
        "tags": [],
        "category_id": "22",
        "privacy_status": "private",
        "status": "draft",
        "youtube_id": "",
        "s3_key": "",
        "thumbnail_s3_key": "",
        "scheduled_at": "",
        "error_message": "",
        "created_at": "2025-01-02T03:04:05+00:00",
        "updated_at": "2025-01-02T03:04:05+00:00",
    }
    snapshot_created = existing["created_at"]
    body = models.UpdateVideoRequest(title="New Title")

    assert main._now is models._now
    fetch = AsyncMock(return_value=copy.deepcopy(existing))
    put = AsyncMock(return_value={"ok": True})
    now = MagicMock(return_value="2026-12-18T12:00:00+00:00")
    with (
        patch.object(main, "_fetch_item", new=fetch),
        patch.object(main, "_put_item", new=put),
        patch.object(main, "_now", new=now),
    ):
        response = asyncio.run(main.update_video("test-video", body))

    fetch.assert_awaited_once_with(main.APP_PARTITION, "test-video")
    now.assert_called_once_with()
    put.assert_awaited_once()
    payload = put.await_args.args[0]
    assert payload["updated_at"] == "2026-12-18T12:00:00+00:00"
    assert payload["created_at"] == snapshot_created
    assert payload["created_at"] != payload["updated_at"]
    assert payload["title"] == "New Title"
    assert response.created_at == snapshot_created
    assert datetime.fromisoformat(payload["updated_at"]).utcoffset() is not None
    assert datetime.fromisoformat(payload["created_at"]).utcoffset() is not None


def test_models_now_helper_is_annotated_documented_and_iso():
    assert inspect.signature(models._now, eval_str=True).return_annotation is str
    assert models._now.__doc__
    value = models._now()
    assert isinstance(value, str)
    assert datetime.fromisoformat(value).utcoffset() == timedelta(0)
