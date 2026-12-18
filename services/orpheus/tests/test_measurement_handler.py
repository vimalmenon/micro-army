import asyncio
import inspect
from datetime import datetime
from unittest.mock import AsyncMock, patch

import main
import models


def test_measure_tts_cost_handler_is_async_and_delegates_to_builder_with_asyncio_run():
    assert inspect.iscoroutinefunction(main.measure_tts_cost)
    body = models.SpeechRequest(input="Hello", voice="nova", response_format="wav")
    sentinel = models.MeasuredCost(
        character_count=5,
        billed_cost=0.00008,
        audio_format="wav",
        created_at="2026-12-18T12:00:00+00:00",
        updated_at="2026-12-18T12:00:00+00:00",
    )
    builder = AsyncMock(return_value=sentinel)
    with patch.object(main, "build_tts_cost_measurement", new=builder):
        result = asyncio.run(main.measure_tts_cost(body))

    assert result is sentinel
    builder.assert_awaited_once_with("Hello", voice="nova", response_format="wav")

    route = next(
        r for r in main.app.routes if getattr(r, "path", None) == "/tts/measure"
    )
    assert getattr(route, "response_model", None) is models.MeasuredCost
    assert "POST" in route.methods


def test_tts_measure_endpoint_returns_measured_cost_model(client, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "azure")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "azure-key")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    synth = AsyncMock(return_value=b"AZURE-AUDIO")
    with patch.object(main, "synthesize_speech", new=synth):
        resp = client.post(
            "/tts/measure",
            json={
                "model": "tts-1",
                "input": "Hello world",
                "voice": "alloy",
                "response_format": "mp3",
            },
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["character_count"] == 11
    assert data["audio_format"] == "mp3"
    expected_cost = round(11 * main.TTS_COST_PER_MILLION_CHARS["azure"] / 1_000_000, 6)
    assert data["billed_cost"] == expected_cost > 0
    assert datetime.fromisoformat(data["created_at"]).utcoffset() is not None
    assert data["created_at"] == data["updated_at"]
    models.MeasuredCost.model_validate(data)
    synth.assert_awaited_once()
    args, kwargs = synth.await_args
    assert args == ("Hello world",)
    assert kwargs["voice"] == "alloy"
    assert kwargs["response_format"] == "mp3"
