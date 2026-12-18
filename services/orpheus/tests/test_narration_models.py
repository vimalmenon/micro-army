import json
from pathlib import Path

import models
import pytest
from models import NarrationRequest, NarrationResponse
from pydantic import ValidationError


def test_narration_request_defaults_and_fields():
    request = NarrationRequest(text="Hello")

    assert request.voice is None
    assert request.model_dump() == {"text": "Hello", "voice": None}
    assert set(NarrationRequest.model_fields) == {"text", "voice"}


def test_narration_request_voice_override_and_trimmed_text():
    request = NarrationRequest(text="  Hello  ", voice="alloy")

    assert request.model_dump() == {"text": "Hello", "voice": "alloy"}


def test_narration_request_requires_text():
    with pytest.raises(ValidationError, match="text"):
        NarrationRequest()


@pytest.mark.parametrize("text", ["", "   "])
def test_narration_request_rejects_blank_text(text):
    with pytest.raises(ValidationError, match="text"):
        NarrationRequest(text=text)


def test_narration_request_rejects_extra_fields():
    with pytest.raises(ValidationError, match="extra_forbidden"):
        NarrationRequest(text="Hello", model="tts-1")


def test_narration_response_success_serializes():
    response = NarrationResponse(
        success=True, audio_base64="YXVkaW8=", content_type="audio/mp3"
    )
    expected = {
        "success": True,
        "audio_base64": "YXVkaW8=",
        "content_type": "audio/mp3",
        "error": None,
    }

    assert response.error is None
    assert response.model_dump() == expected
    assert json.loads(response.model_dump_json()) == expected
    assert set(NarrationResponse.model_fields) == {
        "success",
        "audio_base64",
        "content_type",
        "error",
    }


def test_narration_response_fail_soft():
    response = NarrationResponse(success=False, error="upstream unavailable")

    assert response.model_dump() == {
        "success": False,
        "audio_base64": None,
        "content_type": None,
        "error": "upstream unavailable",
    }


def test_models_source_excludes_sensitive_literals_and_imports():
    source = Path(models.__file__).read_text(encoding="utf-8")

    for forbidden in ('"sk-', '"Bearer ', "import telegram", "import git", "subprocess"):
        assert forbidden not in source
