import asyncio
import inspect
from unittest.mock import AsyncMock

import main


def test_handler_is_async_and_exposes_routes():
    handler = main.kokoro_speech_handler
    assert inspect.iscoroutinefunction(handler)
    assert inspect.signature(handler).return_annotation is not inspect.Signature.empty
    assert handler.__doc__
    paths = [route.path for route in main.app.routes]
    assert "/internal/kokoro/speech" in paths
    assert "/kokoro/speech" in paths


def test_handler_delegates_to_helper_and_returns_audio_bytes_and_content_type(
    monkeypatch,
):
    helper = AsyncMock(return_value=b"MP3AUDIO")
    monkeypatch.setattr(main, "synthesize_kokoro_speech", helper)

    body = main.KokoroSpeechRequest(input="Hello", voice="af_heart", response_format="mp3")
    response = asyncio.run(main.kokoro_speech_handler(body))

    helper.assert_awaited_once_with(
        "Hello", voice="af_heart", response_format="mp3", model="kokoro"
    )
    assert response.body == b"MP3AUDIO"
    assert response.media_type == "audio/mpeg"
    assert response.headers["content-type"].startswith("audio/mpeg")


def test_handler_returns_wav_content_type(monkeypatch):
    helper = AsyncMock(return_value=b"WAV")
    monkeypatch.setattr(main, "synthesize_kokoro_speech", helper)

    body = main.KokoroSpeechRequest(text="Hi", response_format="wav")
    response = asyncio.run(main.kokoro_speech_handler(body))

    helper.assert_awaited_once_with(
        "Hi", voice="af_heart", response_format="wav", model="kokoro"
    )
    assert response.media_type == "audio/wav"
    assert response.body == b"WAV"


def test_handler_does_not_raise_on_upstream_failure(monkeypatch):
    helper = AsyncMock(return_value=None)
    monkeypatch.setattr(main, "synthesize_kokoro_speech", helper)

    body = main.KokoroSpeechRequest(input="Hello")
    response = asyncio.run(main.kokoro_speech_handler(body))

    assert response.status_code == 502
    assert "unavailable" in response.body.decode().lower()


def test_handler_accepts_tuple_helper_result(monkeypatch):
    helper = AsyncMock(return_value=(b"OGG", "audio/ogg"))
    monkeypatch.setattr(main, "synthesize_kokoro_speech", helper)

    body = main.KokoroSpeechRequest(input="Hello")
    response = asyncio.run(main.kokoro_speech_handler(body))

    assert response.media_type == "audio/ogg"
    assert response.body == b"OGG"
