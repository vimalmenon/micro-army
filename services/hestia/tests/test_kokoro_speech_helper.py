import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

import main


@pytest.fixture
def kokoro_client(monkeypatch):
    async_client = MagicMock()
    post = AsyncMock()
    async_client.return_value.__aenter__.return_value.post = post
    monkeypatch.setattr(main.httpx, "AsyncClient", async_client)
    monkeypatch.setattr(main.settings, "kokoro_svc_url", "http://kokoro.test/")
    return async_client, post


def test_kokoro_speech_helper_contract():
    helper = main.synthesize_kokoro_speech
    assert inspect.iscoroutinefunction(helper)
    assert inspect.signature(helper).return_annotation is not inspect.Signature.empty
    assert helper.__doc__
    assert main.kokoro_speech is helper
    assert main.request_kokoro_speech is helper
    assert main.build_kokoro_speech_client is helper


def test_kokoro_speech_success(kokoro_client, caplog):
    async_client, post = kokoro_client
    post.return_value = MagicMock(status_code=200, content=b"AUDIO")

    with caplog.at_level(logging.INFO):
        result = asyncio.run(main.synthesize_kokoro_speech("Hello"))

    assert result == b"AUDIO"
    assert "Kokoro speech synthesized: 5 bytes" in caplog.text
    async_client.assert_called_once_with(timeout=30.0)
    post.assert_awaited_once_with(
        "http://kokoro.test/v1/audio/speech",
        json={
            "model": "kokoro",
            "input": "Hello",
            "voice": "af_heart",
            "response_format": "mp3",
        },
        headers={},
    )


def test_kokoro_speech_non_200(kokoro_client, caplog):
    _, post = kokoro_client
    post.return_value = MagicMock(status_code=503, text="down")

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(main.synthesize_kokoro_speech("Hello"))

    assert result is None
    assert "Kokoro speech returned 503: down" in caplog.text


def test_kokoro_speech_connection_error(kokoro_client, caplog):
    _, post = kokoro_client
    post.side_effect = httpx.ConnectError("refused")

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(main.synthesize_kokoro_speech("Hello"))

    assert result is None
    assert "Kokoro speech failed: refused" in caplog.text
