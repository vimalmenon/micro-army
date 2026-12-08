"""Tests for the POST /ask RAG endpoint."""

from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from rag import _keywords


class TestKeywords:
    def test_extracts_content_words_and_drops_stopwords(self):
        assert _keywords("What is Clio connected to?") == ["clio"]
        assert _keywords("How does the contact form work?") == ["contact", "form"]
        assert _keywords("Tell me about Pythia") == ["pythia"]

    def test_empty_for_all_stopwords(self):
        assert _keywords("what is it?") == []

    def test_apps_running_question(self):
        assert _keywords("What all apps are running?") == ["apps", "running"]


class TestAsk:
    def test_ask_returns_answer_and_sources(self, client):
        articles = [
            {"id": "clio", "title": "Clio — DynamoDB persistence", "content": "content one", "tags": []},
            {"id": "athena", "title": "Athena — Wiki", "content": "content two", "tags": []},
        ]

        with (
            patch("rag.search_articles", new=AsyncMock(return_value=articles)),
            patch("rag.generate", new=AsyncMock(return_value="Synthesized answer")),
        ):
            resp = client.post("/ask", json={"question": "What is Clio connected to?"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["answer"] == "Synthesized answer"
        # exact-id match ("clio") ranks above the others
        assert data["sources"] == [
            {"id": "clio", "title": "Clio — DynamoDB persistence"},
            {"id": "athena", "title": "Athena — Wiki"},
        ]

    def test_ask_no_results_returns_graceful_answer(self, client):
        with patch("rag.search_articles", new=AsyncMock(return_value=[])):
            resp = client.post("/ask", json={"question": "What is zorp?"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["sources"] == []
        assert "relevant articles" in data["answer"]

    def test_ask_upstream_error_returns_502(self, client):
        with patch("rag.search_articles", new=AsyncMock(side_effect=UpstreamError("boom"))):
            resp = client.post("/ask", json={"question": "What is Clio?"})

        assert resp.status_code == 502
