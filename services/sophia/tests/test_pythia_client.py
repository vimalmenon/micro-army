"""Tests for the Pythia (LLM) client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from athena_client import UpstreamError
from pythia_client import generate


class TestGenerate:
    def test_generate_returns_text(self):
        with patch("pythia_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"text": "The answer is 42."}
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)

            result = asyncio.run(generate("what is 6x7?", "context text"))

        assert result == "The answer is 42."

    def test_generate_non_200_raises_upstream_error(self):
        with patch("pythia_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 503
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)

            with pytest.raises(UpstreamError):
                asyncio.run(generate("what is 6x7?", "context text"))
