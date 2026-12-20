import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, MagicMock

import main
import pytest


@pytest.fixture
def kokoro_http(monkeypatch):
    post = AsyncMock()
    async_client = MagicMock()
    async_client.return_value.__aenter__.return_value.post = post
    monkeypatch.setattr(main.httpx, "AsyncClient", async_client)
    monkeypatch.setattr(
        main.settings, "kokoro_svc_url", "http://kokoro.asyncmock:8880/"
    )
    return async_client, post


def test_kokoro_helper_success_with_asyncmock(kokoro_http, caplog):
    _, post = kokoro_http
    post.return_value = MagicMock(status_code=200, content=b"KOKORO-MP3")

    with caplog.at_level(logging.INFO, logger=main.__name__):
        result = asyncio.run(
            main.synthesize_kokoro_speech(
                "Hello", voice="af_heart", response_format="mp3"
            )
        )

    assert result == b"KOKORO-MP3"
    post.assert_awaited_once_with(
        "http://kokoro.asyncmock:8880/v1/audio/speech",
        json={
            "model": "kokoro",
            "input": "Hello",
            "voice": "af_heart",
            "response_format": "mp3",
        },
        headers={},
    )
    assert "Kokoro speech synthesized: 10 bytes" in caplog.text
    assert inspect.iscoroutinefunction(main.synthesize_kokoro_speech)


def test_kokoro_helper_failure_paths_return_none_and_log_error(kokoro_http, caplog):
    _, post = kokoro_http
    post.return_value = MagicMock(status_code=503, text="unavailable")

    with caplog.at_level(logging.ERROR, logger=main.__name__):
        result = asyncio.run(main.synthesize_kokoro_speech("Hello"))

    assert result is None
    assert "Kokoro speech returned 503: unavailable" in caplog.text

    post.side_effect = RuntimeError("socket exploded")
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger=main.__name__):
        result = asyncio.run(main.synthesize_kokoro_speech("Hello"))

    assert result is None
    assert "Kokoro speech failed: socket exploded" in caplog.text


def test_kokoro_handler_success_with_asyncmock(monkeypatch):
    helper = AsyncMock(return_value=b"MP3BYTES")
    monkeypatch.setattr(main, "synthesize_kokoro_speech", helper)

    body = main.KokoroSpeechRequest(
        input="Hello", voice="af_heart", response_format="mp3"
    )
    response = asyncio.run(main.kokoro_speech_handler(body))

    helper.assert_awaited_once_with(
        "Hello", voice="af_heart", response_format="mp3", model="kokoro"
    )
    assert response.body == b"MP3BYTES"
    assert response.media_type == "audio/mpeg"


def test_kokoro_handler_error_path_raises_unexpected_helper_exception(monkeypatch):
    helper = AsyncMock(side_effect=RuntimeError("kokoro upstream crashed"))
    monkeypatch.setattr(main, "synthesize_kokoro_speech", helper)

    body = main.KokoroSpeechRequest(input="Hello")
    with pytest.raises(RuntimeError, match="kokoro upstream crashed"):
        asyncio.run(main.kokoro_speech_handler(body))

    helper.assert_awaited_once()


def test_kokoro_handler_success_but_reports_unavailable_as_502_json(monkeypatch):
    helper = AsyncMock(return_value=None)
    monkeypatch.setattr(main, "synthesize_kokoro_speech", helper)

    body = main.KokoroSpeechRequest(text="Hello")
    response = asyncio.run(main.kokoro_speech_handler(body))

    assert response.status_code == 502
    assert response.body == b'{"detail":"Kokoro speech unavailable"}'
    helper.assert_awaited_once_with(
        "Hello", voice="af_heart", response_format="mp3", model="kokoro"
    )
