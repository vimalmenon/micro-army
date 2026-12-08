"""Tests for the POST /ask RAG endpoint."""

from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


class TestAsk:
    def test_ask_returns_answer_and_sources(self, client):
        search_results = [{"id": "a1"}, {"id": "a2"}]
        articles = [
            {"id": "a1", "title": "Article One", "content": "content one", "tags": []},
            {"id": "a2", "title": "Article Two", "content": "content two", "tags": []},
        ]

        with (
            patch("rag.search_articles", new=AsyncMock(return_value=search_results)),
            patch("rag.get_article", new=AsyncMock(side_effect=articles)),
            patch("rag.generate", new=AsyncMock(return_value="Synthesized answer")),
        ):
            resp = client.post("/ask", json={"question": "what is X?"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["answer"] == "Synthesized answer"
        assert data["sources"] == [
            {"id": "a1", "title": "Article One"},
            {"id": "a2", "title": "Article Two"},
        ]

    def test_ask_no_results_returns_graceful_answer(self, client):
        with (
            patch("rag.search_articles", new=AsyncMock(return_value=[])),
        ):
            resp = client.post("/ask", json={"question": "what is X?"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["sources"] == []
        assert "relevant articles" in data["answer"]

    def test_ask_upstream_error_returns_502(self, client):
        with patch("rag.search_articles", new=AsyncMock(side_effect=UpstreamError("boom"))):
            resp = client.post("/ask", json={"question": "what is X?"})

        assert resp.status_code == 502
