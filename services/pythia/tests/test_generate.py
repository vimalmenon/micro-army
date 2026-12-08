"""Tests for the generic /generate LLM endpoint and the shared llm.generate helper.

Covers: llm.generate happy path (with/without system prompt) and error path,
plus the POST /generate endpoint returning 200 and 502. All mocks, no network.

The service resolves its LLM helper via the top-level ``llm`` module
(``from llm import generate``), so settings are patched at ``llm.settings``.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


# ── llm.generate (direct) ──────────────────────────────────────────────────────


class TestGenerateHelper:
    """llm.generate happy path and error path with httpx.AsyncClient mocked."""

    @pytest.fixture(autouse=True)
    def mock_llm_settings(self):
        """Patch settings so the helper uses predictable URL/model/key."""
        with patch("llm.settings") as mock_settings:
            mock_settings.llm_api_key = "sk-test-key"
            mock_settings.llm_base_url = "https://fake-llm.test/v1"
            mock_settings.llm_model = "test-model"
            yield

    @pytest.fixture
    def mock_httpx_client(self):
        """Mock httpx.AsyncClient so no real HTTP calls are made."""
        with patch("httpx.AsyncClient") as mock_cls:
            client = AsyncMock()
            mock_cls.return_value.__aenter__.return_value = client
            yield client

    async def test_generate_happy_path(self, mock_httpx_client):
        """generate returns the assistant reply text on 200."""
        from llm import generate

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "Hello, world!"}}],
        }
        mock_httpx_client.post.return_value = mock_response

        text = await generate("Say hello")

        assert text == "Hello, world!"
        mock_httpx_client.post.assert_awaited_once()
        call_args = mock_httpx_client.post.call_args
        assert "chat/completions" in call_args[0][0]
        assert call_args[1]["headers"]["Authorization"] == "Bearer sk-test-key"
        assert call_args[1]["json"]["model"] == "test-model"
        assert call_args[1]["json"]["messages"] == [
            {"role": "user", "content": "Say hello"}
        ]

    async def test_generate_with_system_prompt(self, mock_httpx_client):
        """generate prepends a system message when one is provided."""
        from llm import generate

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "ok"}}],
        }
        mock_httpx_client.post.return_value = mock_response

        await generate("Hello", system="You are a helpful assistant")

        messages = mock_httpx_client.post.call_args[1]["json"]["messages"]
        assert messages == [
            {"role": "system", "content": "You are a helpful assistant"},
            {"role": "user", "content": "Hello"},
        ]

    async def test_generate_non_200_raises(self, mock_httpx_client):
        """generate raises LLMError on a non-200 upstream response."""
        from llm import LLMError, generate

        mock_response = MagicMock()
        mock_response.status_code = 502
        mock_response.text = "upstream error"
        mock_httpx_client.post.return_value = mock_response

        with pytest.raises(LLMError):
            await generate("Hello")


# ── POST /generate endpoint ────────────────────────────────────────────────────


class TestGenerateEndpoint:
    """FastAPI /generate endpoint via TestClient, httpx.AsyncClient mocked."""

    @pytest.fixture(autouse=True)
    def mock_llm_settings(self):
        with patch("llm.settings") as mock_settings:
            mock_settings.llm_api_key = "sk-test-key"
            mock_settings.llm_base_url = "https://fake-llm.test/v1"
            mock_settings.llm_model = "test-model"
            yield

    @pytest.fixture
    def mock_httpx_client(self):
        with patch("httpx.AsyncClient") as mock_cls:
            client = AsyncMock()
            mock_cls.return_value.__aenter__.return_value = client
            yield client

    def test_generate_endpoint_returns_200(self, mock_httpx_client):
        """POST /generate returns 200 with the LLM text."""
        from src.main import app

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "Hello from endpoint"}}],
        }
        mock_httpx_client.post.return_value = mock_response

        client = TestClient(app)
        resp = client.post("/generate", json={"prompt": "Hi"})

        assert resp.status_code == 200
        body = resp.json()
        assert body["text"] == "Hello from endpoint"

    def test_generate_endpoint_returns_502_on_failure(self, mock_httpx_client):
        """POST /generate returns 502 with detail when the LLM call fails."""
        from src.main import app

        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.text = "upstream boom"
        mock_httpx_client.post.return_value = mock_response

        client = TestClient(app)
        resp = client.post("/generate", json={"prompt": "Hi"})

        assert resp.status_code == 502
        body = resp.json()
        assert "detail" in body
