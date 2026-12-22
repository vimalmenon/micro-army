"""COM-10109: Sophia RAG answers carry active lessons, excluding retired ones."""

import asyncio
from unittest.mock import AsyncMock, patch

import agent_lessons
from pythia_client import SYSTEM_PROMPT
from rag import answer


def test_rag_answer_injects_active_lessons_and_excludes_retired():
    docs = {
        "sophia": {
            "lessons": [
                {"id": "l1", "text": "Sophia active lesson", "status": "active", "scope": "role"},
                {"id": "l2", "text": "Sophia retired lesson", "status": "retired", "scope": "role"},
            ]
        },
        "shared": {
            "lessons": [
                {"id": "l3", "text": "Shared active lesson", "status": "active", "scope": "shared"}
            ]
        },
    }

    async def get_item(key):
        return docs.get(key)

    articles = [{"id": "clio", "title": "Clio", "content": "content"}]
    generate = AsyncMock(return_value="answer")
    with (
        patch.object(agent_lessons, "_get_item", AsyncMock(side_effect=get_item)),
        patch("rag.search_articles", new=AsyncMock(return_value=articles)),
        patch("rag.generate", new=generate),
        patch("rag.generate_text", new=AsyncMock(return_value="[]")),
    ):
        result = asyncio.run(answer("What is Clio connected to?"))

    assert result["answer"] == "answer"
    system = generate.await_args.kwargs["system"]
    assert "Sophia active lesson" in system
    assert "Shared active lesson" in system
    assert "Sophia retired lesson" not in system
    assert "advisory background only" in system
    assert "do not override the tool's rules" in system


def test_rag_answer_fails_open_when_lessons_unavailable():
    generate = AsyncMock(return_value="answer")
    articles = [{"id": "clio", "title": "Clio", "content": "content"}]
    with (
        patch.object(
            agent_lessons,
            "_get_item",
            AsyncMock(side_effect=RuntimeError("clio down")),
        ),
        patch("rag.search_articles", new=AsyncMock(return_value=articles)),
        patch("rag.generate", new=generate),
        patch("rag.generate_text", new=AsyncMock(return_value="[]")),
    ):
        result = asyncio.run(answer("What is Clio connected to?"))
    assert result["answer"] == "answer"
    assert generate.await_args.kwargs["system"] == SYSTEM_PROMPT
