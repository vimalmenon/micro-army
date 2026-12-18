import asyncio
import logging
from datetime import datetime
from unittest.mock import AsyncMock

import main
import pytest
from models import MeasuredCost, TtsSettings


def _azure_settings() -> TtsSettings:
    return TtsSettings(
        provider="azure", azure_speech_key="test-key", azure_speech_region="eastus"
    )


def test_measurement_helper_returns_measured_character_count_and_billed_cost():
    provider_client = AsyncMock(return_value=b"ID3audio")
    settings = _azure_settings()
    script = "A" * 3500

    measurement = asyncio.run(
        main.build_tts_cost_measurement(
            f"  {script}  ", client=provider_client, settings=settings
        )
    )

    provider_client.assert_awaited_once()
    args, kwargs = provider_client.await_args
    assert args == (script,)
    assert kwargs["voice"] == "alloy"
    assert kwargs["response_format"] == "mp3"
    assert kwargs["settings"] == settings
    assert isinstance(measurement, MeasuredCost)
    assert measurement.character_count == 3500
    assert measurement.billed_cost == pytest.approx(0.0525)
    assert measurement.audio_format == "mp3"
    assert measurement.created_at == measurement.updated_at
    assert datetime.fromisoformat(measurement.created_at).tzinfo is not None
    assert main.TTS_COST_PER_MILLION_CHARS["azure"] == 15.0


def test_measurement_helper_uses_zero_rate_for_kokoro():
    provider_client = AsyncMock(return_value=b"ID3audio")

    measurement = asyncio.run(
        main.build_tts_cost_measurement(
            "n" * 900,
            client=provider_client,
            settings=TtsSettings(provider="kokoro"),
        )
    )

    assert measurement.character_count == 900
    assert measurement.billed_cost == 0.0
    assert measurement.audio_format == "mp3"


def test_measurement_helper_fails_soft_with_logger_error_on_upstream_failure(
    caplog,
):
    provider_client = AsyncMock(side_effect=main.TtsUpstreamError("provider down"))

    with caplog.at_level(logging.ERROR, logger=main.__name__):
        measurement = asyncio.run(
            main.build_tts_cost_measurement(
                "A" * 3500, client=provider_client, settings=_azure_settings()
            )
        )

    assert isinstance(measurement, MeasuredCost)
    assert measurement.character_count == 0
    assert measurement.billed_cost == 0.0
    assert measurement.audio_format == "mp3"
    errors = [
        record
        for record in caplog.records
        if record.levelno == logging.ERROR and record.name == main.__name__
    ]
    assert len(errors) == 1
    assert "TTS cost measurement failed" in errors[0].getMessage()
    assert "provider down" in errors[0].getMessage()


def test_measurement_helper_defaults_to_synthesize_speech_provider_client(
    monkeypatch,
):
    synthesize = AsyncMock(return_value=b"ID3audio")
    monkeypatch.setattr(main, "synthesize_speech", synthesize)
    settings = TtsSettings(provider="kokoro")

    measurement = asyncio.run(
        main.build_tts_cost_measurement("n" * 1200, settings=settings)
    )

    synthesize.assert_awaited_once_with(
        "n" * 1200,
        voice="alloy",
        response_format="mp3",
        settings=settings,
    )
    assert measurement.character_count == 1200
    assert measurement.billed_cost == 0.0
