"""Tests for the Pythia compatibility shim."""

import asyncio
from unittest.mock import AsyncMock, patch

from pythia_client import generate, generate_text


def test_generate_text_delegates():
    with patch("rag_client.generate_text", new=AsyncMock(return_value="text")) as mock:
        assert asyncio.run(generate_text("prompt", system="system")) == "text"
    mock.assert_awaited_once_with("prompt", system="system")


def test_generate_delegates():
    history = [{"question": "old", "answer": "answer"}]
    with patch("rag_client.generate", new=AsyncMock(return_value="answer")) as mock:
        assert asyncio.run(generate("question", "context", history)) == "answer"
    mock.assert_awaited_once_with("question", "context", history=history)
