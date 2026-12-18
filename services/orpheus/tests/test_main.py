import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import main
import pytest
from models import TtsSettings

DEFAULT_PAYLOAD = {
    "model": "tts-1",
    "input": "Hello",
    "voice": "alloy",
    "response_format": "mp3",
}


def _mock_http_client(post):
    client = MagicMock()
    client.post = post
    cls = MagicMock()
    cls.return_value.__aenter__ = AsyncMock(return_value=client)
    cls.return_value.__aexit__ = AsyncMock(return_value=False)
    return cls, client


def _ok_response(content=b"ID3audio"):
    return MagicMock(status_code=200, content=content, text="")


def test_build_tts_settings_reads_infisical_secret_mapping(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "kokoro")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "env-key")

    settings = main.build_tts_settings(
        {
            "TTS_PROVIDER": "azure",
            "AZURE_SPEECH_KEY": "infisical-secret",
            "AZURE_SPEECH_REGION": "eastus",
            "KOKORO_BASE_URL": "http://kokoro.internal:8880",
        }
    )

    assert settings.provider == "azure"
    assert settings.azure_speech_key == settings.api_key == "infisical-secret"
    assert settings.azure_speech_region == "eastus"
    assert settings.base_url == "https://eastus.tts.speech.microsoft.com"
    assert settings.speech_endpoint == f"{settings.base_url}/v1/audio/speech"
    assert settings.is_configured
    assert "infisical-secret" not in repr(settings)


def test_build_tts_settings_from_env_injected_by_infisical(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "kokoro")
    monkeypatch.setenv("KOKORO_BASE_URL", "http://kokoro.local:8880/v1")
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)

    settings = main.build_tts_settings()

    assert settings.provider == "kokoro"
    assert settings.speech_endpoint == "http://kokoro.local:8880/v1/audio/speech"
    assert settings.is_configured


def test_build_tts_payload_openai_compatible_shape():
    expected = {
        "model": "tts-1",
        "input": "Hello",
        "voice": "nova",
        "response_format": "wav",
    }

    for provider in ("kokoro", "azure"):
        settings = TtsSettings.from_infisical({"TTS_PROVIDER": provider})
        assert (
            main.build_tts_payload(
                settings, "Hello", model="tts-1", voice="nova", response_format="wav"
            )
            == expected
        )


def test_provider_selection_azure_uses_region_endpoint_and_bearer_key():
    settings = TtsSettings(
        provider="azure",
        azure_speech_key="azure-secret",
        azure_speech_region="eastus",
        kokoro_base_url="",
    )
    post = AsyncMock(return_value=_ok_response(b"AZUREBYTES"))
    cls, _ = _mock_http_client(post)

    with (
        patch.object(main.httpx, "AsyncClient", cls),
        patch.object(
            main, "correlation_headers", return_value={"X-Correlation-ID": "tts-test"}
        ),
    ):
        result = asyncio.run(main.synthesize_speech("Hello", settings=settings))

    assert result == b"AZUREBYTES"
    cls.assert_called_once_with(timeout=30.0)
    post.assert_awaited_once_with(
        "https://eastus.tts.speech.microsoft.com/v1/audio/speech",
        json=DEFAULT_PAYLOAD,
        headers={
            "Authorization": "Bearer azure-secret",
            "X-Correlation-ID": "tts-test",
        },
    )


def test_provider_selection_kokoro_uses_kokoro_base_url_without_auth():
    settings = TtsSettings(
        provider="kokoro",
        kokoro_base_url="http://kokoro.internal:8880/v1",
        azure_speech_key="unused-azure-key",
    )
    post = AsyncMock(return_value=_ok_response(b"KOKOROBYTES"))
    cls, _ = _mock_http_client(post)

    with patch.object(main.httpx, "AsyncClient", cls):
        result = asyncio.run(main.synthesize_speech("Hello", settings=settings))

    assert result == b"KOKOROBYTES"
    post.assert_awaited_once()
    args, kwargs = post.await_args
    assert args == ("http://kokoro.internal:8880/v1/audio/speech",)
    assert kwargs["json"] == DEFAULT_PAYLOAD
    assert "Authorization" not in kwargs["headers"]


def test_unconfigured_provider_raises_before_http():
    settings = TtsSettings(
        provider="azure",
        azure_speech_region="eastus",
        azure_speech_key="",
        kokoro_base_url="",
    )

    with patch.object(main.httpx, "AsyncClient") as cls:
        with pytest.raises(main.TtsUpstreamError, match="not configured"):
            asyncio.run(main.synthesize_speech("Hello", settings=settings))

    cls.assert_not_called()


def test_upstream_non_2xx_raises_and_logs(caplog):
    settings = TtsSettings.from_infisical({"TTS_PROVIDER": "kokoro"})
    post = AsyncMock(
        return_value=MagicMock(status_code=500, content=b"", text="provider exploded")
    )
    cls, _ = _mock_http_client(post)

    with (
        patch.object(main.httpx, "AsyncClient", cls),
        caplog.at_level(logging.ERROR, logger="main"),
        pytest.raises(main.TtsUpstreamError, match="returned 500"),
    ):
        asyncio.run(main.synthesize_speech("Hello", settings=settings))

    post.assert_awaited_once()
    assert "TTS provider kokoro returned 500: provider exploded" in caplog.messages


def test_upstream_network_failure_raises_and_logs(caplog):
    settings = TtsSettings.from_infisical({"TTS_PROVIDER": "kokoro"})
    post = AsyncMock(side_effect=httpx.ConnectError("connection refused"))
    cls, _ = _mock_http_client(post)

    with (
        patch.object(main.httpx, "AsyncClient", cls),
        caplog.at_level(logging.ERROR, logger="main"),
        pytest.raises(main.TtsUpstreamError, match="connection refused"),
    ):
        asyncio.run(main.synthesize_speech("Hello", settings=settings))

    assert "TTS provider kokoro request failed: connection refused" in caplog.messages


def test_synthesize_uses_secrets_mapping_when_settings_omitted(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "azure")
    post = AsyncMock(return_value=_ok_response())
    cls, _ = _mock_http_client(post)

    with patch.object(main.httpx, "AsyncClient", cls):
        asyncio.run(
            main.synthesize_speech(
                "Hello",
                secrets={
                    "TTS_PROVIDER": "kokoro",
                    "KOKORO_BASE_URL": "http://kokoro.from-secrets:8880",
                },
            )
        )

    post.assert_awaited_once()
    assert post.await_args.args == ("http://kokoro.from-secrets:8880/v1/audio/speech",)


def test_tts_speech_endpoint_success_and_failure(client, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "kokoro")
    monkeypatch.setenv("KOKORO_BASE_URL", "http://kokoro.route:8880")
    post = AsyncMock(
        side_effect=[
            _ok_response(b"MP3BYTES"),
            _ok_response(b"WAVBYTES"),
            MagicMock(status_code=500, content=b"", text="provider exploded"),
        ]
    )
    cls, _ = _mock_http_client(post)

    with patch.object(main.httpx, "AsyncClient", cls):
        resp = client.post(
            "/tts/speech",
            json=DEFAULT_PAYLOAD,
            headers={"X-Correlation-ID": "tts-route"},
        )
        wav_payload = {**DEFAULT_PAYLOAD, "voice": "nova", "response_format": "wav"}
        wav = client.post("/tts/speech", json=wav_payload)
        failed = client.post("/tts/speech", json=DEFAULT_PAYLOAD)
        invalid = client.post("/tts/speech", json={"input": " "})

    assert resp.status_code == 200
    assert resp.content == b"MP3BYTES"
    assert resp.headers["content-type"] in {"audio/mp3", "audio/mpeg"}
    assert post.await_args_list[0].kwargs["headers"]["X-Correlation-ID"] == "tts-route"
    assert wav.status_code == 200
    assert wav.content == b"WAVBYTES"
    assert wav.headers["content-type"] == "audio/wav"
    assert post.await_args_list[1].kwargs["json"] == wav_payload
    assert failed.status_code == 502
    assert "TTS synthesis failed" in failed.json()["detail"]
    assert invalid.status_code == 422
    assert post.await_count == 3


def test_tts_speech_endpoint_broad_exception_caught(client, monkeypatch, caplog):
    monkeypatch.setattr(
        main, "synthesize_speech", AsyncMock(side_effect=RuntimeError("boom"))
    )

    with caplog.at_level(logging.ERROR, logger="main"):
        resp = client.post("/tts/speech", json={"input": "Hello"})

    assert resp.status_code == 502
    assert "TTS synthesis failed: boom" in resp.json()["detail"]
    assert "TTS synthesis failed: boom" in caplog.messages


@pytest.mark.parametrize(
    ("method", "path", "fn", "payload"),
    [
        ("GET", "/youtube/channel/UC123", "get_channel_info", None),
        ("GET", "/youtube/channel/UC123/videos", "list_channel_videos", None),
        ("GET", "/youtube/channel/UC123/playlists", "list_playlists", None),
        ("GET", "/youtube/video/abc123", "get_video_details", None),
        ("GET", "/youtube/video/abc123/stats", "get_video_stats", None),
        (
            "PATCH",
            "/youtube/video/abc123/metadata",
            "update_video_metadata",
            {"title": "New"},
        ),
        ("POST", "/youtube/video/abc123/comment", "post_comment", {"text": "hello"}),
    ],
)
def test_youtube_endpoints_map_unexpected_errors_to_502(
    client, method, path, fn, payload
):
    with patch(f"main.{fn}", side_effect=RuntimeError("boom")):
        resp = client.request(method, path, json=payload)

    assert resp.status_code == 502
    assert resp.json()["detail"] == "YouTube API error: boom"


def test_thumbnail_endpoint_maps_unexpected_error_to_502(client, tmp_path):
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"img")

    with (
        patch("main._download_s3_to_temp", AsyncMock(return_value=str(thumb))),
        patch("main.set_video_thumbnail", side_effect=RuntimeError("boom")),
    ):
        resp = client.post(
            "/youtube/video/abc123/thumbnail", json={"s3_key": "thumbs/key/thumb.jpg"}
        )

    assert resp.status_code == 502
    assert "YouTube API error: boom" in resp.json()["detail"]


def test_upload_requires_s3_key_returns_400(client, mock_dynamo_transport):
    resp = client.post("/videos/test-video/upload")

    assert resp.status_code == 400
    assert "No video file in S3" in resp.json()["detail"]


def test_publish_requires_youtube_id_returns_400(client, mock_dynamo_transport):
    resp = client.post("/videos/test-video/publish", json={"privacy_status": "public"})

    assert resp.status_code == 400
    assert "Video not uploaded yet" in resp.json()["detail"]


def test_per_record_failure_does_not_cause_nonzero_exit(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[{"ok": 1}, RuntimeError("bad record"), {"ok": 3}])

    with caplog.at_level(logging.INFO, logger="main"):
        code = asyncio.run(
            main.run_batch_with_exit(
                [{"id": "r1"}, {"id": "r2"}, {"id": "r3"}],
                processor,
                startup_check=startup,
            )
        )

    assert code == 0
    startup.assert_awaited_once()
    assert processor.await_count == 3
    assert "Failed to process record: bad record" in caplog.text
    assert (
        "main",
        logging.ERROR,
        "Failed to process record: bad record",
    ) in caplog.record_tuples
    assert (
        "main",
        logging.INFO,
        "run summary: success=2 failed=1",
    ) in caplog.record_tuples


def test_clio_unreachable_startup_raises_and_exits_before_processing(monkeypatch):
    startup = AsyncMock(side_effect=main.ClioUnreachableError("clio down"))
    processor = AsyncMock()
    records = [{"id": "r1"}, {"id": "r2"}]

    with pytest.raises(main.ClioUnreachableError, match="clio down"):
        asyncio.run(main.run_batch_with_exit(records, processor, startup_check=startup))

    processor.assert_not_awaited()
    startup.assert_awaited_once()

    monkeypatch.setattr(
        main,
        "build_clio_startup_check",
        AsyncMock(side_effect=main.ClioUnreachableError("clio down")),
    )
    assert main.main([]) == 1


def test_zero_successful_records_returns_nonzero_exit(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[RuntimeError("a"), RuntimeError("b")])

    with caplog.at_level(logging.INFO, logger="main"):
        code = asyncio.run(
            main.run_batch_with_exit(
                [{"id": "1"}, {"id": "2"}], processor, startup_check=startup
            )
        )

    assert code == 1
    assert "run summary: success=0 failed=2" in caplog.text
    assert (
        asyncio.run(main.run_batch_with_exit([], AsyncMock(), startup_check=startup))
        == 1
    )


def test_final_summary_logs_success_and_failure_counts(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[{"ok": 1}, {"ok": 2}, RuntimeError("boom")])

    with caplog.at_level(logging.INFO, logger="main"):
        code = asyncio.run(
            main.run_batch_with_exit(
                [{"id": "1"}, {"id": "2"}, {"id": "3"}],
                processor,
                startup_check=startup,
            )
        )

    assert code == 0
    messages = [r.getMessage() for r in caplog.records if r.name == "main"]
    assert "run summary: success=2 failed=1" in messages
    assert "batch finished: processed=2 failed=1 exit=0" in messages
