import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import main
import pytest


def _mock_http_client(post):
    client = MagicMock()
    client.post = post
    cls = MagicMock()
    cls.return_value.__aenter__ = AsyncMock(return_value=client)
    cls.return_value.__aexit__ = AsyncMock(return_value=False)
    return cls, client


def _ok_response():
    return MagicMock(status_code=200, content=b"ID3narration", text="")


def test_narration_job_fetches_infisical_secret_and_synthesizes_with_it():
    infisical_client = AsyncMock()
    infisical_client.get_secrets = AsyncMock(
        return_value={
            "TTS_PROVIDER": "azure",
            "AZURE_SPEECH_KEY": "infisical-azure-key",
            "AZURE_SPEECH_REGION": "eastus",
        }
    )

    async def run_job():
        secrets = await infisical_client.get_secrets()
        assert secrets["AZURE_SPEECH_KEY"] == "infisical-azure-key"
        return await main.synthesize_speech("Full narration script", secrets=secrets)

    post = AsyncMock(return_value=_ok_response())
    cls, _ = _mock_http_client(post)
    with (
        patch.object(main.httpx, "AsyncClient", cls),
        patch.object(
            main,
            "correlation_headers",
            return_value={"X-Correlation-ID": "narration-test"},
        ),
    ):
        result = asyncio.run(run_job())

    assert result == b"ID3narration"
    infisical_client.get_secrets.assert_awaited_once()
    post.assert_awaited_once()
    args, kwargs = post.await_args
    assert args == ("https://eastus.tts.speech.microsoft.com/v1/audio/speech",)
    assert kwargs["json"]["input"] == "Full narration script"
    assert {"model", "voice", "response_format"} <= kwargs["json"].keys()
    assert kwargs["headers"]["Authorization"] == "Bearer infisical-azure-key"
    assert kwargs["headers"]["X-Correlation-ID"] == "narration-test"


def test_narration_job_fails_when_infisical_secret_reference_missing():
    infisical_client = AsyncMock()
    infisical_client.get_secrets = AsyncMock(
        return_value={"TTS_PROVIDER": "azure", "AZURE_SPEECH_REGION": "eastus"}
    )

    async def run_job():
        secrets = await infisical_client.get_secrets()
        return await main.synthesize_speech("Hi", secrets=secrets)

    with patch.object(main.httpx, "AsyncClient") as cls:
        with pytest.raises(main.TtsUpstreamError, match="not configured"):
            asyncio.run(run_job())

    infisical_client.get_secrets.assert_awaited_once()
    cls.assert_not_called()


def test_narration_job_fails_when_infisical_client_raises():
    infisical_client = AsyncMock()
    infisical_client.get_secrets = AsyncMock(
        side_effect=RuntimeError("infisical unreadable")
    )

    async def run_job():
        secrets = await infisical_client.get_secrets()
        return await main.synthesize_speech("Hi", secrets=secrets)

    with patch.object(main.httpx, "AsyncClient") as cls:
        with pytest.raises(RuntimeError, match="infisical unreadable"):
            asyncio.run(run_job())

    infisical_client.get_secrets.assert_awaited_once()
    cls.assert_not_called()
