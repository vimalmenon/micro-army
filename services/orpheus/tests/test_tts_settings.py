import re
from pathlib import Path

import models
import pytest
from models import DEFAULT_KOKORO_BASE_URL, SpeechRequest, TtsSettings
from pydantic import ValidationError


@pytest.fixture(autouse=True)
def clear_tts_env(monkeypatch):
    for key in (
        "TTS_PROVIDER",
        "AZURE_SPEECH_KEY",
        "AZURE_SPEECH_REGION",
        "KOKORO_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_defaults_are_provider_agnostic_and_snake_case():
    settings = TtsSettings()
    assert settings.provider == "kokoro"
    assert settings.azure_speech_key == ""
    assert settings.azure_speech_region == ""
    assert settings.kokoro_base_url == DEFAULT_KOKORO_BASE_URL
    assert settings.base_url == DEFAULT_KOKORO_BASE_URL
    assert settings.api_key == ""
    assert settings.is_configured

    settings_fields = set(TtsSettings.model_fields)
    request_fields = set(SpeechRequest.model_fields)
    assert settings_fields == {
        "provider",
        "azure_speech_key",
        "azure_speech_region",
        "kokoro_base_url",
    }
    assert request_fields == {"model", "input", "voice", "response_format"}
    assert all(
        re.fullmatch(r"[a-z][a-z0-9_]*", field)
        for field in settings_fields | request_fields
    )


def test_env_driven_settings(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", " Azure-Speech ")
    monkeypatch.setenv("AZURE_SPEECH_KEY", " key-from-infisical ")
    monkeypatch.setenv("AZURE_SPEECH_REGION", " eastus ")
    monkeypatch.setenv("KOKORO_BASE_URL", " https://kokoro.example/v1/ ")

    settings = TtsSettings()
    assert settings.provider == "azure"
    assert settings.azure_speech_key == "key-from-infisical"
    assert settings.azure_speech_region == "eastus"
    assert settings.kokoro_base_url == "https://kokoro.example/v1"
    assert settings.base_url == "https://eastus.tts.speech.microsoft.com"
    assert settings.api_key == "key-from-infisical"
    assert settings.is_configured
    assert (
        settings.speech_endpoint
        == "https://eastus.tts.speech.microsoft.com/v1/audio/speech"
    )
    assert TtsSettings.from_env() == settings


def test_azure_requires_key_and_region_when_selected():
    no_key = TtsSettings(provider="azure", azure_speech_region="eastus")
    assert not no_key.is_configured
    assert no_key.api_key == ""

    no_region = TtsSettings(provider="azure", azure_speech_key="test-key")
    assert no_region.base_url == ""
    assert no_region.speech_endpoint == ""
    assert not no_region.is_configured

    assert TtsSettings(
        provider="azure", azure_speech_key="test-key", azure_speech_region="eastus"
    ).is_configured


def test_kokoro_base_url_trailing_slash_and_validation():
    root = TtsSettings(kokoro_base_url="http://127.0.0.1:8880/")
    assert root.kokoro_base_url == "http://127.0.0.1:8880"
    assert root.speech_endpoint == "http://127.0.0.1:8880/v1/audio/speech"

    versioned = TtsSettings(kokoro_base_url="http://127.0.0.1:8880/v1//")
    assert versioned.speech_endpoint == "http://127.0.0.1:8880/v1/audio/speech"

    for invalid_url in ("ftp://bad", "not-a-url", "https:///v1"):
        with pytest.raises(
            ValidationError, match=r"kokoro_base_url must be an http\(s\) URL"
        ):
            TtsSettings(kokoro_base_url=invalid_url)

    empty = TtsSettings(kokoro_base_url="")
    assert not empty.is_configured
    assert empty.speech_endpoint == ""


def test_invalid_provider_rejected(monkeypatch):
    with pytest.raises(ValidationError, match="provider"):
        TtsSettings(provider="elevenlabs")

    monkeypatch.setenv("TTS_PROVIDER", "openai")
    with pytest.raises(ValidationError, match="provider"):
        TtsSettings()


def test_from_infisical_accepts_env_and_snake_case_keys(monkeypatch):
    monkeypatch.setenv("AZURE_SPEECH_KEY", "ambient-key")
    azure = TtsSettings.from_infisical(
        {
            "TTS_PROVIDER": " Azure_Speech ",
            "provider": "kokoro",
            "AZURE_SPEECH_KEY": "k1",
            "azure_speech_key": "lower-priority",
            "AZURE_SPEECH_REGION": "westeurope",
            "KOKORO_BASE_URL": "http://kokoro.internal:8880",
        }
    )
    assert azure.provider == "azure"
    assert azure.azure_speech_key == "k1"
    assert azure.azure_speech_region == "westeurope"
    assert azure.kokoro_base_url == "http://kokoro.internal:8880"

    kokoro = TtsSettings.from_infisical(
        {"provider": "kokoro", "kokoro_base_url": "http://localhost:8880"}
    )
    assert kokoro.provider == "kokoro"
    assert kokoro.kokoro_base_url == "http://localhost:8880"

    fallback = TtsSettings.from_infisical(
        {"TTS_PROVIDER": " ", "tts_provider": "kokoro_tts", "AZURE_SPEECH_KEY": "  "}
    )
    assert fallback == TtsSettings.from_infisical({})
    assert fallback.provider == "kokoro"
    assert fallback.azure_speech_key == ""
    assert fallback.azure_speech_region == ""
    assert fallback.kokoro_base_url == DEFAULT_KOKORO_BASE_URL


def test_azure_key_is_not_in_repr_but_preserved():
    secret = "test-secret-key-value"
    settings = TtsSettings(provider="azure", azure_speech_key=secret)
    assert secret not in repr(settings)
    assert settings.azure_speech_key == secret
    assert settings.model_dump()["azure_speech_key"] == secret


def test_openai_compatible_request_shape_identical_across_providers():
    kokoro = TtsSettings(provider="kokoro", azure_speech_key="test-key")
    azure = TtsSettings(
        provider="azure", azure_speech_key="test-key", azure_speech_region="eastus"
    )
    expected = {
        "model": "tts-1",
        "input": "Hello world",
        "voice": "alloy",
        "response_format": "mp3",
    }
    for settings in (kokoro, azure):
        assert settings.build_speech_request("Hello world").model_dump() == expected
        assert settings.speech_payload("Hello world") == expected
        assert settings.speech_payload(
            "Hello world",
            model="custom-model",
            voice="custom-voice",
            response_format="wav",
        ) == {
            **expected,
            "model": "custom-model",
            "voice": "custom-voice",
            "response_format": "wav",
        }

    assert kokoro.base_url != azure.base_url
    assert kokoro.api_key == ""
    assert azure.api_key == "test-key"
    assert kokoro.speech_endpoint != azure.speech_endpoint
    assert SpeechRequest(input="Hi").model_dump() == {**expected, "input": "Hi"}

    for blank in ("", " \t"):
        with pytest.raises(ValidationError, match="input"):
            SpeechRequest(input=blank)
    with pytest.raises(ValidationError, match="response_format"):
        SpeechRequest(input="Hi", response_format="ogg")


def test_no_secrets_hardcoded_or_telegram_git_reads():
    assert TtsSettings().azure_speech_key == ""
    source = Path(models.__file__).read_text(encoding="utf-8")
    for unexpected in (
        '"sk-',
        '"Bearer ',
        "import telegram",
        "import git",
        "subprocess",
    ):
        assert unexpected not in source
