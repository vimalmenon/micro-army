import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from rag import _keywords, _persona_intent, answer, suggest_actions


def test_keywords_and_persona_intents():
    assert _keywords("What is Clio connected to?") == ["clio"]
    assert _keywords("what is it?") == []
    assert _persona_intent("Who are you?") == "identity"
    assert _persona_intent("What can you do?") == "capabilities"
    assert _persona_intent("Hello") == "greeting"
    assert _persona_intent("Thanks") == "thanks"
    assert _persona_intent("hello how do I deploy clio") is None


def test_persona_answers():
    assert "Sophia" in asyncio.run(answer("Who are you?"))["answer"]
    assert "logs" in asyncio.run(answer("What can you do?"))["answer"].lower()
    assert "welcome" in asyncio.run(answer("Thanks"))["answer"].lower()


def test_no_results_and_success():
    with patch("rag.search_articles", new=AsyncMock(return_value=[])):
        assert asyncio.run(answer("What is zorp?"))["sources"] == []
    articles = [
        {"id": "clio", "title": "Clio", "content": "content"},
        {"id": "athena", "title": "Athena", "content": "more"},
    ]
    with (
        patch("rag.search_articles", new=AsyncMock(return_value=articles)),
        patch("rag.generate", new=AsyncMock(return_value="answer")),
        patch("rag.generate_text", new=AsyncMock(return_value="[]")),
    ):
        result = asyncio.run(answer("What is Clio connected to?"))
    assert result["answer"] == "answer"
    assert result["sources"][0]["id"] == "clio"


def test_upstream_error_and_action_parsing():
    with patch("rag.search_articles", new=AsyncMock(side_effect=UpstreamError("boom"))):
        try:
            asyncio.run(answer("What is Clio?"))
        except UpstreamError:
            pass
        else:
            raise AssertionError("expected UpstreamError")
    for raw, expected in (
        ('[{"type":"restart_deployment","target":"pythia-api"}]', 1),
        ('```json\n[{"type":"delete_pod","target":"hestia"}]\n```', 1),
        ("not json", 0),
    ):
        with patch("rag.generate_text", new=AsyncMock(return_value=raw)):
            assert len(asyncio.run(suggest_actions("q", "a"))) == expected
