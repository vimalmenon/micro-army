import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from athena_client import UpstreamError
from pythia_client import _truncate_history, generate, generate_text


def response(status, data=None):
    item = MagicMock(status_code=status, text="error")
    item.json.return_value = data or {}
    return item


def test_generate_and_generate_text():
    with patch("pythia_client.httpx.AsyncClient") as http:
        http.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response(200, {"text": "ok"})
        )
        assert (
            asyncio.run(generate("q", "context", [{"question": "old", "answer": "a"}]))
            == "ok"
        )
        assert asyncio.run(generate_text("prompt", system="system")) == "ok"


def test_non_200_raises():
    with patch("pythia_client.httpx.AsyncClient") as http:
        http.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response(503)
        )
        with pytest.raises(UpstreamError):
            asyncio.run(generate("q", "c"))
        with pytest.raises(UpstreamError):
            asyncio.run(generate_text("p"))


def test_truncate_history():
    history = [{"question": f"q{i}", "answer": f"a{i}"} for i in range(5)]
    assert _truncate_history(None, 8, 8000, 2000) == []
    assert _truncate_history(history, 2, 0, 0) == history[-2:]
    assert _truncate_history(history, 0, 0, 0) == history
    result = _truncate_history([{"question": "q", "answer": "x" * 100}], 0, 0, 20)
    assert len(f"Q: {result[0]['question']}\nA: {result[0]['answer']}") <= 20
    assert (
        _truncate_history([history[0], "bad", history[1]], 8, 8000, 2000) == history[:2]
    )
