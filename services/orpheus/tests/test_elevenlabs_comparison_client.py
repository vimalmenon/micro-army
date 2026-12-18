"""Tests for the fail-soft ElevenLabs comparison client."""

import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from elevenlabs_comparison import (
    ElevenLabsComparisonClient,
    build_elevenlabs_client,
    build_elevenlabs_comparison_client,
)

TEST_API_KEY = "secret-key-123"


@pytest.fixture
def mock_post():
    post = AsyncMock()
    context = MagicMock()
    context.__aenter__.return_value.post = post
    with patch("elevenlabs_comparison.httpx.AsyncClient", return_value=context):
        yield post


def test_build_helper_contract():
    synthesize = ElevenLabsComparisonClient.synthesize
    assert inspect.iscoroutinefunction(synthesize)
    assert inspect.signature(synthesize).return_annotation is not inspect.Signature.empty
    assert inspect.getdoc(synthesize)
    client = build_elevenlabs_comparison_client(api_key=TEST_API_KEY)
    assert isinstance(client, ElevenLabsComparisonClient)
    assert build_elevenlabs_client is build_elevenlabs_comparison_client
    assert client.remaining_quota == 30_000


def test_tracks_quota_and_refuses_request_exceeding_30000(mock_post, caplog):
    mock_post.return_value = MagicMock(status_code=200, content=b"AUDIO", text="")
    client = ElevenLabsComparisonClient(api_key=TEST_API_KEY)

    r1 = asyncio.run(client.synthesize("a" * 100))
    assert r1.status == "ok"
    assert r1.audio == b"AUDIO"
    assert r1.byte_length == 5
    assert client.remaining_quota == 29_900

    with caplog.at_level(logging.ERROR):
        r2 = asyncio.run(client.synthesize("b" * 30_000))
    assert r2.status == "quota_exceeded"
    assert r2.audio == b""
    assert client.remaining_quota == 29_900
    assert mock_post.await_count == 1
    assert "quota exceeded" in caplog.text

    r3 = asyncio.run(client.synthesize("c" * 29_900))
    assert r3.status == "ok"
    assert client.remaining_quota == 0
    r4 = asyncio.run(client.synthesize("d"))
    assert r4.status == "quota_exceeded"
    assert mock_post.await_count == 2


def test_upstream_429_logs_structured_error_without_crashing_or_leaking_key(
    mock_post, caplog
):
    mock_post.return_value = MagicMock(
        status_code=429, content=b"", text=f"rate limited: {TEST_API_KEY}"
    )
    client = ElevenLabsComparisonClient(api_key=TEST_API_KEY)

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(client.synthesize("Hello"))
    assert result.status == "error_429"
    assert result.audio == b""
    assert client.remaining_quota == 30_000
    assert "provider=elevenlabs" in caplog.text
    assert "status=429" in caplog.text
    assert "rate limited" in caplog.text
    assert TEST_API_KEY not in caplog.text
    assert mock_post.await_count == 1
    assert mock_post.await_args.kwargs["headers"]["xi-api-key"] == TEST_API_KEY
    assert mock_post.await_args.kwargs["json"] == {
        "text": "Hello",
        "model_id": "eleven_multilingual_v2",
    }
    assert mock_post.await_args.args[0].endswith(
        "/v1/text-to-speech/21m00Tcm4TlvDq8ikWAM"
    )


def test_upstream_400_and_broad_exception_paths(mock_post, caplog):
    mock_post.side_effect = [
        MagicMock(status_code=400, content=b"", text="bad request"),
        httpx.ConnectError(f"refused: {TEST_API_KEY}"),
    ]
    client = ElevenLabsComparisonClient(api_key=TEST_API_KEY)

    r400 = asyncio.run(client.synthesize("Hello"))
    rconn = asyncio.run(client.synthesize("Hello"))
    assert r400.status == "error_400"
    assert rconn.status == "error"
    assert client.remaining_quota == 30_000
    assert "provider=elevenlabs status=400" in caplog.text
    assert "error_type=ConnectError message=refused" in caplog.text
    assert TEST_API_KEY not in caplog.text


@pytest.mark.parametrize("status_code, content", [(200, b""), (500, b"error")])
def test_unexpected_response_does_not_consume_quota(mock_post, caplog, status_code, content):
    mock_post.return_value = MagicMock(status_code=status_code, content=content, text="")
    client = ElevenLabsComparisonClient()

    result = asyncio.run(client.synthesize("Hello"))
    assert (result.status, result.audio, result.byte_length) == ("error", b"", 0)
    assert client.remaining_quota == 30_000
    assert f"status={status_code} error_type=unexpected_response" in caplog.text
