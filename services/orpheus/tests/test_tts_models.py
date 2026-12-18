import models
import pytest
from models import SCRIPT_60S, TTSRequest, TTSResult
from pydantic import ValidationError


def test_script_60s_length_and_punctuation():
    assert 850 <= len(SCRIPT_60S) <= 950
    assert SCRIPT_60S.rstrip()[-1] in ".!?"


@pytest.mark.parametrize("provider", ["azure", "kokoro"])
def test_tts_request_trims_script_and_serializes(provider):
    request = TTSRequest(provider=provider, script="  Hello  ")

    assert request.model_dump() == {"provider": provider, "script": "Hello"}


def test_tts_request_rejects_extra_fields():
    with pytest.raises(ValidationError, match="extra_forbidden"):
        models.TTSRequest(provider="azure", script="Hello", voice="alloy")


def test_tts_request_requires_script():
    with pytest.raises(ValidationError, match="script"):
        TTSRequest(provider="azure")


@pytest.mark.parametrize(
    ("script", "message"),
    [("", "string_too_short"), ("   ", "script must not be blank")],
)
def test_tts_request_rejects_blank_script(script, message):
    with pytest.raises(ValidationError, match=message):
        TTSRequest(provider="azure", script=script)


def test_tts_request_rejects_invalid_provider():
    with pytest.raises(ValidationError, match="literal_error"):
        TTSRequest(provider="unknown", script="Hello")


def test_tts_result_serializes():
    result = TTSResult(
        audio=b"audio", duration_seconds=1.25, byte_length=5, status="ok"
    )

    assert result.model_dump() == {
        "audio": b"audio",
        "duration_seconds": 1.25,
        "byte_length": 5,
        "status": "ok",
    }


def test_tts_result_defaults_to_ok_and_accepts_zero():
    result = TTSResult(audio=b"", duration_seconds=0, byte_length=0)

    assert result.status == "ok"


@pytest.mark.parametrize(
    ("duration_seconds", "byte_length", "field"),
    [(-0.1, 5, "duration_seconds"), (1.25, -1, "byte_length")],
)
def test_tts_result_rejects_negative_measurements(duration_seconds, byte_length, field):
    with pytest.raises(ValidationError, match=field):
        TTSResult(
            audio=b"audio", duration_seconds=duration_seconds, byte_length=byte_length
        )


def test_tts_result_rejects_extra_fields():
    with pytest.raises(ValidationError, match="extra_forbidden"):
        TTSResult(
            audio=b"audio", duration_seconds=1.25, byte_length=5, provider="azure"
        )
