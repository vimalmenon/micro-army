import asyncio
from unittest.mock import AsyncMock, patch

from log_rag import answer_logs


def test_answer_logs_with_lines():
    with (
        patch("log_rag.query_logs", new=AsyncMock(return_value=["line"])),
        patch("log_rag.generate", new=AsyncMock(return_value="answer")),
    ):
        result = asyncio.run(answer_logs("what errors?"))
    assert result["answer"] == "answer"
    assert result["sources"][0]["title"] == "Loki (1 lines)"


def test_answer_logs_without_lines():
    with patch("log_rag.query_logs", new=AsyncMock(return_value=[])):
        result = asyncio.run(answer_logs("what errors?"))
    assert "matching log lines" in result["answer"]
