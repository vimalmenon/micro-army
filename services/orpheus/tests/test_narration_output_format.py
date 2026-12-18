"""Narration output format contract required by the video pipeline.

The Remotion video pipeline plays the narration audio (``<Audio src={audioUrl} />``
in the YouTubeShorts composition) and renders an H.264 MP4, so the narration
provider output must be a 24 kHz mono MP3 stream.
"""

import asyncio
import base64
from unittest.mock import AsyncMock, MagicMock, patch

import main
import pytest
from fastapi import Response
from models import SpeechRequest, TtsSettings

# Expected format required by the video pipeline, defined once as constants.
EXPECTED_CONTAINER = "mp3"
EXPECTED_AUDIO_CODEC = "mp3"
EXPECTED_SAMPLE_RATE = 24000
EXPECTED_CHANNELS = 1

# Sample of the current default provider output (Kokoro / Azure OpenAI-compatible
# speech endpoint: MPEG Layer III MP3, 24 kHz, mono, 32 kb/s, no ID3/Xing frame),
# generated with ffmpeg from a short sine tone.
PROVIDER_MP3_SAMPLE = base64.b64decode(
    "//NExAASUG54H1gYAFZJbgF3rvWHVOmOoO09uhbA1tNrTWkzlAR0Aa63fjcYlkojEspKSxgD4Pg+D9QIOy5/gg6c6fOcv5zp5cEHSgDD+TBDl/d/hjpVMAhQwuHqsc1B//NExAkUSTJsAZyAAGY7ax7I/AxBnyxgYVQB8JAmcSAYbCiWNGmzOBZKDbULCfxS"
    "QlIQsQH/GZGVJoixAv/MSdIqZF4vf/mJdLqQNN/KhIGhKEv+DSo+hJWhwn6h8EAD//NExAoTgFosVd4AAJa0BAGmB6FkYVA+RgnBomEqIkeTr3BnvCHmFKFQYKoJxgtgTGAAAeWRL0q3ONIsd1aHamq+N/6Pu/9noR/Zv932ff/pgeUMAX4FQAzAXBNMIMGs"
    "//NExA8VQHY4AV4QAMLcUMwtROzISG6N+aWkyhyUzFnCZMD8B0CAWGBEAIihZi9JKLFJSYc2ACHA+HxGHygIOBBxc+XPqDEEN5d6sMdb/6/1/+mMOxua/w4U4dk5lo/6//NExA0UcTKgAZlYAJg6j2S7/AnHWT5NTv46CYcJ8OdP+bnzQ0ONbDr/83PvNGM2"
    "1u//z73nAwf/LgQMA+BP+GAfAgYB8Cf/hgHwIGAfAgY/rkxBTUUzLjEwMKqqqqqq//NExA4AAANIAcAAAKqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq"
)

_MPEG_VERSIONS = {0b00: "2.5", 0b10: "2", 0b11: "1"}
_MPEG_LAYERS = {0b01: "mp3", 0b10: "mp2", 0b11: "mp1"}
_SAMPLE_RATES = {
    "1": (44100, 48000, 32000),
    "2": (22050, 24000, 12000),
    "2.5": (11025, 12000, 8000),
}


@pytest.fixture(autouse=True)
def clear_tts_env(monkeypatch):
    for key in (
        "TTS_PROVIDER",
        "AZURE_SPEECH_KEY",
        "AZURE_SPEECH_REGION",
        "KOKORO_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)


def _mock_http_client(post):
    client = MagicMock()
    client.post = post
    cls = MagicMock()
    cls.return_value.__aenter__ = AsyncMock(return_value=client)
    cls.return_value.__aexit__ = AsyncMock(return_value=False)
    return cls, client


def _ok_response():
    return MagicMock(status_code=200, content=PROVIDER_MP3_SAMPLE, text="")


def _parse_mp3_stream(audio: bytes) -> dict[str, object]:
    """Parse the first MPEG audio frame header into container/stream properties."""
    offset = 0
    if audio[:3] == b"ID3":
        size = 0
        for byte in audio[6:10]:
            size = (size << 7) | (byte & 0x7F)
        offset = 10 + size

    header = None
    for index in range(offset, len(audio) - 3):
        if audio[index] == 0xFF and (audio[index + 1] & 0xE0) == 0xE0:
            header = audio[index : index + 4]
            break
    assert header is not None, "no MPEG audio frame sync found in narration output"

    version_bits = (header[1] >> 3) & 0b11
    layer_bits = (header[1] >> 1) & 0b11
    sample_rate_index = (header[2] >> 2) & 0b11
    channel_mode = (header[3] >> 6) & 0b11

    version = _MPEG_VERSIONS[version_bits]
    return {
        "container": "mp3",
        "codec": _MPEG_LAYERS[layer_bits],
        "sample_rate": _SAMPLE_RATES[version][sample_rate_index],
        "channels": 1 if channel_mode == 0b11 else 2,
    }


def test_narration_provider_output_matches_video_pipeline_format():
    settings = TtsSettings()
    assert settings.provider == "kokoro"
    assert (
        main.build_tts_payload(settings, "Full narration script")["response_format"]
        == EXPECTED_CONTAINER
    )

    post = AsyncMock(return_value=_ok_response())
    cls, _ = _mock_http_client(post)
    with patch.object(main.httpx, "AsyncClient", cls):
        audio = asyncio.run(
            main.synthesize_speech("Full narration script", settings=settings)
        )

    stream = _parse_mp3_stream(audio)
    assert stream["container"] == EXPECTED_CONTAINER
    assert stream["codec"] == EXPECTED_AUDIO_CODEC
    assert stream["sample_rate"] == EXPECTED_SAMPLE_RATE
    assert stream["channels"] == EXPECTED_CHANNELS


def test_tts_speech_route_returns_video_pipeline_audio_container():
    post = AsyncMock(return_value=_ok_response())
    cls, _ = _mock_http_client(post)
    with patch.object(main.httpx, "AsyncClient", cls):
        response = asyncio.run(
            main.tts_speech(SpeechRequest(input="Full narration script"))
        )

    assert isinstance(response, Response)
    assert response.media_type == f"audio/{EXPECTED_CONTAINER}"
    assert _parse_mp3_stream(response.body) == {
        "container": EXPECTED_CONTAINER,
        "codec": EXPECTED_AUDIO_CODEC,
        "sample_rate": EXPECTED_SAMPLE_RATE,
        "channels": EXPECTED_CHANNELS,
    }
