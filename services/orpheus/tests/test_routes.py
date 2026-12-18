"""Tests for orpheus FastAPI routes."""

import asyncio
import logging
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, call, patch

import httpx
import main
import models
import pytest
import youtube
from fastapi import status
from googleapiclient.errors import HttpError

# Default video item used in mock responses
DEFAULT_VIDEO_ITEM = {
    "app": "youtube",
    "id": "test-video",
    "title": "Test Video",
    "description": "Test description",
    "tags": ["test"],
    "category_id": "22",
    "privacy_status": "private",
    "status": "draft",
    "youtube_id": "",
    "s3_key": "",
    "thumbnail_s3_key": "",
    "scheduled_at": "",
    "error_message": "",
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-01-01T00:00:00Z",
}


class TestHealth:
    def test_returns_ok(self, client, mock_dynamo_transport):
        resp = client.get("/health")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json() == {"status": "ok", "service": "orpheus"}


class TestCreateVideo:
    def test_creates_successfully(self, client, mock_dynamo_transport):
        body = {
            "id": "my-first-video",
            "title": "My First Video",
            "description": "A test video description",
            "tags": ["test", "demo"],
        }
        resp = client.post("/videos", json=body)
        assert resp.status_code == status.HTTP_201_CREATED
        data = resp.json()
        assert data["id"] == "my-first-video"
        assert data["title"] == "My First Video"
        assert data["app"] == "youtube"
        assert data["status"] == "draft"
        assert data["privacy_status"] == "private"
        assert data["created_at"] != ""
        assert data["created_at"] == data["updated_at"]

    def test_dynamo_svc_error(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_status = 500
        resp = client.post(
            "/videos",
            json={"id": "fails", "title": "Fail", "description": "Body", "tags": []},
        )
        assert resp.status_code == 502
        assert "Upstream error" in resp.json()["detail"]

    def test_missing_id(self, client, mock_dynamo_transport):
        resp = client.post("/videos", json={"title": "Missing ID"})
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_invalid_privacy(self, client, mock_dynamo_transport):
        resp = client.post(
            "/videos",
            json={"id": "v1", "title": "V1", "privacy_status": "invalid"},
        )
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


class TestListVideos:
    def test_lists_videos(self, client, mock_dynamo_transport):
        mock_dynamo_transport.scan_items = [
            {
                "app": "youtube",
                "id": "v1",
                "title": "Video 1",
                "description": "Desc 1",
                "tags": ["test"],
                "category_id": "22",
                "privacy_status": "private",
                "status": "draft",
                "youtube_id": "",
                "s3_key": "",
                "thumbnail_s3_key": "",
                "scheduled_at": "",
                "error_message": "",
                "created_at": "",
                "updated_at": "",
            },
            {
                "app": "youtube",
                "id": "v2",
                "title": "Video 2",
                "description": "Desc 2",
                "tags": ["demo"],
                "category_id": "22",
                "privacy_status": "unlisted",
                "status": "uploaded",
                "youtube_id": "abc123",
                "s3_key": "",
                "thumbnail_s3_key": "",
                "scheduled_at": "",
                "error_message": "",
                "created_at": "",
                "updated_at": "",
            },
        ]
        resp = client.get("/videos")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 2
        assert len(data["videos"]) == 2

    def test_filter_by_status(self, client, mock_dynamo_transport):
        mock_dynamo_transport.scan_items = [
            {
                "app": "youtube",
                "id": "v1",
                "title": "V1",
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
                "created_at": "",
                "updated_at": "",
            },
            {
                "app": "youtube",
                "id": "v2",
                "title": "V2",
                "description": "",
                "tags": [],
                "category_id": "22",
                "privacy_status": "unlisted",
                "status": "uploaded",
                "youtube_id": "abc123",
                "s3_key": "",
                "thumbnail_s3_key": "",
                "scheduled_at": "",
                "error_message": "",
                "created_at": "",
                "updated_at": "",
            },
        ]
        resp = client.get("/videos?status=uploaded")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 1
        assert data["videos"][0]["id"] == "v2"


class TestGetVideo:
    def test_gets_existing(self, client, mock_dynamo_transport):
        resp = client.get("/videos/test-video")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == "test-video"
        assert data["app"] == "youtube"

    def test_returns_404(self, client, mock_dynamo_transport):
        mock_dynamo_transport.item_missing = True
        resp = client.get("/videos/nonexistent")
        assert resp.status_code == 404


class TestUpdateVideo:
    def test_updates_title(self, client, mock_dynamo_transport):
        resp = client.put("/videos/test-video", json={"title": "Updated Title"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "Updated Title"

    def test_returns_404(self, client, mock_dynamo_transport):
        mock_dynamo_transport.item_missing = True
        resp = client.put("/videos/nonexistent", json={"title": "Nope"})
        assert resp.status_code == 404

    def test_partial_update(self, client, mock_dynamo_transport):
        resp = client.put("/videos/test-video", json={"tags": ["new-tag"]})
        assert resp.status_code == 200
        data = resp.json()
        assert data["tags"] == ["new-tag"]
        # Original title preserved from fixture
        assert data["title"] == "Test Video"

    def test_update_video_put_item_payload_preserves_created_at_verbatim(
        self, client, mock_dynamo_transport
    ):
        original_created = "2025-01-02T03:04:05+00:00"
        item = {
            **DEFAULT_VIDEO_ITEM,
            "id": "test-video",
            "created_at": original_created,
        }
        mock_dynamo_transport.item_response = {"item": item}
        put = AsyncMock(return_value={"ok": True})

        with patch.object(main, "_put_item", new=put):
            resp = client.put("/videos/test-video", json={"title": "Updated Title"})

        assert resp.status_code == status.HTTP_200_OK
        put.assert_awaited_once()
        payload = put.await_args.args[0]
        assert payload["created_at"] == original_created
        assert payload["title"] == "Updated Title"

    def test_update_video_put_item_payload_updated_at_is_parseable_iso(
        self, client, mock_dynamo_transport
    ):
        item = {**DEFAULT_VIDEO_ITEM, "id": "test-video"}
        mock_dynamo_transport.item_response = {"item": item}
        put = AsyncMock(return_value={"ok": True})

        with patch.object(main, "_put_item", new=put):
            resp = client.put("/videos/test-video", json={"description": "New desc"})

        assert resp.status_code == status.HTTP_200_OK
        put.assert_awaited_once()
        payload = put.await_args.args[0]
        parsed = datetime.fromisoformat(payload["updated_at"])
        assert isinstance(parsed, datetime)
        assert parsed.utcoffset() is not None
        assert payload["created_at"] == DEFAULT_VIDEO_ITEM["created_at"]


class TestDeleteVideo:
    def test_deletes_existing(self, client, mock_dynamo_transport):
        resp = client.delete("/videos/test-video")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "id": "test-video"}

    def test_returns_404(self, client, mock_dynamo_transport):
        mock_dynamo_transport.item_missing = True
        resp = client.delete("/videos/nonexistent")
        assert resp.status_code == 404


class TestScheduleVideo:
    def test_schedules_video(self, client, mock_dynamo_transport):
        body = {"scheduled_at": "2026-07-01T09:00:00Z"}
        resp = client.put("/videos/test-video/schedule", json=body)
        assert resp.status_code == 200
        data = resp.json()
        assert data["scheduled_at"] == "2026-07-01T09:00:00Z"
        assert data["status"] == "scheduled"

    def test_returns_404(self, client, mock_dynamo_transport):
        mock_dynamo_transport.item_missing = True
        resp = client.put(
            "/videos/nonexistent/schedule",
            json={"scheduled_at": "2026-07-01T00:00:00Z"},
        )
        assert resp.status_code == 404

    def test_invalid_datetime(self, client, mock_dynamo_transport):
        resp = client.put(
            "/videos/test-video/schedule", json={"scheduled_at": "not-a-date"}
        )
        assert resp.status_code == 400


# ═══════════════════════════════════════════════
# YouTube Data API endpoint tests
# ═══════════════════════════════════════════════

MOCK_CHANNEL_INFO = {
    "id": "UC_test123",
    "title": "Test Channel",
    "description": "A test channel",
    "custom_url": "@testchannel",
    "published_at": "2020-01-01T00:00:00Z",
    "country": "US",
    "thumbnail_url": "https://yt3.googleusercontent.com/test",
    "subscriber_count": 1000,
    "video_count": 50,
    "view_count": 50000,
    "privacy_status": "public",
}

MOCK_VIDEO_DETAIL = {
    "video_id": "abc123",
    "title": "Test Video",
    "description": "A test video",
    "tags": ["test", "demo"],
    "category_id": "22",
    "published_at": "2024-01-01T00:00:00Z",
    "channel_id": "UC_test123",
    "channel_title": "Test Channel",
    "views": 5000,
    "likes": 200,
    "comments": 50,
    "privacy_status": "public",
    "embeddable": True,
    "license": "youtube",
}

MOCK_VIDEO_STATS = {
    "video_id": "abc123",
    "views": 5000,
    "likes": 200,
    "comments": 50,
}


class TestYouTubeChannelInfo:
    def test_returns_channel_info(self, client):
        with patch("main.get_channel_info", return_value=MOCK_CHANNEL_INFO):
            resp = client.get("/youtube/channel/UC_test123")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == "UC_test123"
        assert data["title"] == "Test Channel"
        assert data["subscriber_count"] == 1000

    def test_returns_404(self, client):
        with patch("main.get_channel_info", side_effect=ValueError("not found")):
            resp = client.get("/youtube/channel/nonexistent")
        assert resp.status_code == 404


class TestYouTubeChannelVideos:
    def test_returns_video_list(self, client):
        mock_videos = [
            {
                "video_id": "v1",
                "title": "Video 1",
                "description": "Desc 1",
                "published_at": "2024-01-01T00:00:00Z",
                "channel_id": "UC_test123",
                "thumbnails": {},
            },
        ]
        with patch("main.list_channel_videos", return_value=mock_videos):
            resp = client.get("/youtube/channel/UC_test123/videos")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["video_id"] == "v1"


class TestYouTubeVideoDetail:
    def test_returns_video_detail(self, client):
        with patch("main.get_video_details", return_value=MOCK_VIDEO_DETAIL):
            resp = client.get("/youtube/video/abc123")
        assert resp.status_code == 200
        data = resp.json()
        assert data["video_id"] == "abc123"
        assert data["title"] == "Test Video"
        assert data["views"] == 5000

    def test_returns_404(self, client):
        with patch("main.get_video_details", side_effect=ValueError("not found")):
            resp = client.get("/youtube/video/nonexistent")
        assert resp.status_code == 404


class TestYouTubeVideoStats:
    def test_returns_stats(self, client):
        with patch("main.get_video_stats", return_value=MOCK_VIDEO_STATS):
            resp = client.get("/youtube/video/abc123/stats")
        assert resp.status_code == 200
        data = resp.json()
        assert data["video_id"] == "abc123"
        assert data["views"] == 5000

    def test_returns_404(self, client):
        with patch("main.get_video_stats", side_effect=ValueError("not found")):
            resp = client.get("/youtube/video/nonexistent/stats")
        assert resp.status_code == 404


class TestYouTubeVideoTranscript:
    def test_returns_transcript(self, client):
        mock_transcript = [
            {"text": "Hello world", "start": 0.0, "duration": 2.5},
            {"text": "This is a test", "start": 2.5, "duration": 3.0},
        ]
        with patch("main.get_transcript", return_value=mock_transcript):
            resp = client.get("/youtube/video/abc123/transcript")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert data[0]["text"] == "Hello world"

    def test_empty_transcript(self, client):
        with patch("main.get_transcript", return_value=[]):
            resp = client.get("/youtube/video/abc123/transcript")
        assert resp.status_code == 200
        assert resp.json() == []


class TestYouTubeUpdateMetadata:
    def test_updates_metadata(self, client):
        with patch("main.update_video_metadata", return_value=True):
            resp = client.patch(
                "/youtube/video/abc123/metadata",
                json={"title": "New Title"},
            )
        assert resp.status_code == 200
        assert resp.json()["success"] is True

    def test_returns_404(self, client):
        with patch("main.update_video_metadata", side_effect=ValueError("not found")):
            resp = client.patch(
                "/youtube/video/nonexistent/metadata",
                json={"title": "Nope"},
            )
        assert resp.status_code == 404


class TestYouTubePostComment:
    def test_posts_comment(self, client):
        with patch("main.post_comment", return_value=True):
            resp = client.post(
                "/youtube/video/abc123/comment",
                json={"text": "Great video!"},
            )
        assert resp.status_code == 200
        assert resp.json()["success"] is True

    def test_missing_text(self, client):
        resp = client.post(
            "/youtube/video/abc123/comment",
            json={},
        )
        assert resp.status_code == 422


class TestContentStatus:
    def test_empty(self, client, mock_dynamo_transport):
        mock_dynamo_transport.scan_items = []
        resp = client.get("/content/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["by_status"] == {}

    def test_counts_by_status(self, client, mock_dynamo_transport):
        mock_dynamo_transport.scan_items = [
            {
                "app": "youtube",
                "id": "v1",
                "title": "V1",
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
                "created_at": "",
                "updated_at": "",
            },
            {
                "app": "youtube",
                "id": "v2",
                "title": "V2",
                "description": "",
                "tags": [],
                "category_id": "22",
                "privacy_status": "unlisted",
                "status": "uploaded",
                "youtube_id": "abc123",
                "s3_key": "",
                "thumbnail_s3_key": "",
                "scheduled_at": "",
                "error_message": "",
                "created_at": "",
                "updated_at": "",
            },
        ]
        resp = client.get("/content/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert data["by_status"] == {"draft": 1, "uploaded": 1}


class TestPublishVideo:
    def test_publishes_video(self, client, mock_dynamo_transport):
        mock_dynamo_transport.item_response = {
            "item": {**DEFAULT_VIDEO_ITEM, "youtube_id": "abc123"}
        }
        with patch("main.publish_video", return_value=True):
            resp = client.post("/videos/test-video/publish", json={})
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "published"
        assert data["privacy_status"] == "public"

    def test_returns_404(self, client, mock_dynamo_transport):
        mock_dynamo_transport.item_missing = True
        resp = client.post("/videos/nonexistent/publish", json={})
        assert resp.status_code == 404

    def test_requires_upload(self, client, mock_dynamo_transport):
        resp = client.post("/videos/test-video/publish", json={})
        assert resp.status_code == 400

    def test_youtube_error(self, client, mock_dynamo_transport):
        mock_dynamo_transport.item_response = {
            "item": {**DEFAULT_VIDEO_ITEM, "youtube_id": "abc123"}
        }
        with patch("main.publish_video", side_effect=Exception("boom")):
            resp = client.post("/videos/test-video/publish", json={})
        assert resp.status_code == 502


class TestPublishVideoHelper:
    def test_publishes_video(self):
        service = MagicMock()
        service.videos().update().execute.return_value = {}

        with patch("youtube.get_youtube_service", return_value=service):
            assert youtube.publish_video("abc123", "public") is True

    def test_raises_http_error(self):
        service = MagicMock()
        service.videos().update().execute.side_effect = HttpError(
            resp=MagicMock(), content=b"err"
        )

        with patch("youtube.get_youtube_service", return_value=service):
            with pytest.raises(HttpError):
                youtube.publish_video("abc123", "public")


def test_orpheus_batch_dry_run_skips_put_item_and_prints_counts(capsys):
    startup = AsyncMock(return_value={"status": "ok"})
    put_item = AsyncMock(return_value={"ok": True})
    records = [{"app": "story", "id": "r1"}, {"app": "story", "id": "r2"}]

    with patch.object(main, "_put_item", new=put_item):
        result = asyncio.run(
            main.run_batch(records, startup_check=startup, apply=False)
        )

    assert result == {"processed": 2, "failed": 0}
    put_item.assert_not_awaited()
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "processed=2" in out
    assert "failed=0" in out


def test_orpheus_batch_apply_true_awaits_put_item_for_each_record():
    startup = AsyncMock(return_value={"status": "ok"})
    put_item = AsyncMock(return_value={"ok": True})
    records = [{"app": "story", "id": "r1"}, {"app": "story", "id": "r2"}]

    with patch.object(main, "_put_item", new=put_item):
        result = asyncio.run(main.run_batch(records, startup_check=startup, apply=True))

    assert result == {"processed": 2, "failed": 0}
    put_item.assert_awaited()
    assert put_item.await_count == 2
    assert [c.args[0] for c in put_item.await_args_list] == records


def test_orpheus_main_dry_run_exits_zero_after_printing_counts_and_apply_writes(
    capsys, monkeypatch
):
    startup = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(main, "build_clio_startup_check", startup)
    put_item = AsyncMock(return_value={"ok": True})
    records = [{"app": "story", "id": "r1"}, {"app": "story", "id": "r2"}]

    with patch.object(main, "_put_item", new=put_item):
        dry_rc = main.main([], records=records, processor=None)
        assert dry_rc == 0
        put_item.assert_not_awaited()
        dry_out = capsys.readouterr().out
        assert "DRY RUN" in dry_out
        assert "processed=2" in dry_out
        assert "failed=0" in dry_out

        apply_rc = main.main(["--apply"], records=records)
        assert apply_rc == 0
        assert put_item.await_count == 2
        assert put_item.await_args_list == [call(record) for record in records]
        assert "DRY RUN" not in capsys.readouterr().out


def test_tts_azure_primary_success_logs_info_with_primary_provider(
    caplog, mock_tts_http
):
    settings = models.TtsSettings(
        provider="azure",
        azure_speech_key="azure-key",
        azure_speech_region="eastus",
        kokoro_base_url="http://kokoro.fallback:8880",
    )
    mock_tts_http.return_value = httpx.Response(200, content=b"AZURE-AUDIO")

    with caplog.at_level(logging.INFO, logger=main.__name__):
        audio = asyncio.run(main.synthesize_speech("Hello", settings=settings))

    assert audio == b"AZURE-AUDIO"
    mock_tts_http.assert_awaited_once()
    args, kwargs = mock_tts_http.await_args
    assert args == ("https://eastus.tts.speech.microsoft.com/v1/audio/speech",)
    assert kwargs["headers"]["Authorization"] == "Bearer azure-key"
    assert kwargs["json"]["input"] == "Hello"
    assert any(
        name == main.__name__
        and level == logging.INFO
        and "TTS synthesized with provider=azure" in message
        and "bytes=11" in message
        for name, level, message in caplog.record_tuples
    )


def test_tts_azure_primary_failure_falls_back_to_kokoro(caplog, mock_tts_http):
    settings = models.TtsSettings(
        provider="azure",
        azure_speech_key="azure-key",
        azure_speech_region="eastus",
        kokoro_base_url="http://kokoro.fallback:8880",
    )
    mock_tts_http.side_effect = [
        httpx.Response(503, text="azure down"),
        httpx.Response(200, content=b"KOKORO-AUDIO"),
    ]

    with caplog.at_level(logging.INFO, logger=main.__name__):
        audio = asyncio.run(main.synthesize_speech("Hello", settings=settings))

    assert audio == b"KOKORO-AUDIO"
    assert mock_tts_http.await_count == 2
    primary, fallback = mock_tts_http.await_args_list
    assert primary.args == ("https://eastus.tts.speech.microsoft.com/v1/audio/speech",)
    assert primary.kwargs["headers"]["Authorization"] == "Bearer azure-key"
    assert fallback.args == ("http://kokoro.fallback:8880/v1/audio/speech",)
    assert "Authorization" not in fallback.kwargs["headers"]
    assert fallback.kwargs["json"] == primary.kwargs["json"]
    assert (
        main.__name__,
        logging.ERROR,
        "TTS provider azure returned 503: azure down",
    ) in caplog.record_tuples
    assert any(
        name == main.__name__
        and level == logging.WARNING
        and "falling back to Kokoro" in message
        for name, level, message in caplog.record_tuples
    )
    assert any(
        name == main.__name__
        and level == logging.INFO
        and "TTS synthesized with provider=kokoro" in message
        and "bytes=12" in message
        for name, level, message in caplog.record_tuples
    )


def test_tts_upstream_failure_on_both_providers_raises_with_pytest_raises(
    caplog, mock_tts_http
):
    settings = models.TtsSettings(
        provider="azure",
        azure_speech_key="azure-key",
        azure_speech_region="eastus",
        kokoro_base_url="http://kokoro.fallback:8880",
    )
    mock_tts_http.side_effect = [
        httpx.Response(500, text="azure failed"),
        httpx.Response(502, text="kokoro failed"),
    ]

    with (
        caplog.at_level(logging.WARNING, logger=main.__name__),
        pytest.raises(main.TtsUpstreamError, match="TTS provider returned 502"),
    ):
        asyncio.run(main.synthesize_speech("Hello", settings=settings))

    assert mock_tts_http.await_count == 2
    assert (
        main.__name__,
        logging.ERROR,
        "TTS provider azure returned 500: azure failed",
    ) in caplog.record_tuples
    assert any(
        name == main.__name__
        and level == logging.WARNING
        and "falling back to Kokoro" in message
        for name, level, message in caplog.record_tuples
    )
    assert (
        main.__name__,
        logging.ERROR,
        "TTS provider kokoro returned 502: kokoro failed",
    ) in caplog.record_tuples


def test_tts_upstream_failure_returns_fail_soft_502_with_logger_error(
    client, mock_tts_http, caplog, monkeypatch
):
    monkeypatch.setenv("TTS_PROVIDER", "azure")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "azure-key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    monkeypatch.setenv("KOKORO_BASE_URL", "http://kokoro.fallback:8880")
    mock_tts_http.side_effect = [
        httpx.Response(500, text="azure down"),
        httpx.Response(500, text="kokoro down"),
    ]

    with caplog.at_level(logging.ERROR, logger=main.__name__):
        resp = client.post(
            "/tts/speech",
            json={
                "model": "tts-1",
                "input": "Hello",
                "voice": "alloy",
                "response_format": "mp3",
            },
        )

    assert resp.status_code == 502
    detail = resp.json()["detail"]
    assert detail.startswith("TTS synthesis failed:")
    assert "TTS provider returned 500" in detail
    assert (main.__name__, logging.ERROR, detail) in caplog.record_tuples
    assert mock_tts_http.await_count == 2
