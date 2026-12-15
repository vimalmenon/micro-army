"""Tests for the POST /ask RAG proxy endpoint."""

from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


def test_ask_forwards_payload_and_returns_response(client):
    result = {
        "answer": "Synthesized answer",
        "sources": [{"id": "clio", "title": "Clio"}],
        "actions": [],
        "conversation_id": "c1",
    }
    with patch(
        "sophia_routes.rag_client.ask", new=AsyncMock(return_value=result)
    ) as ask:
        response = client.post(
            "/ask",
            json={
                "question": "What is Clio?",
                "history": [],
                "conversation_id": "c1",
            },
        )

    assert response.status_code == 200
    assert response.json() == result
    ask.assert_awaited_once_with(
        {"question": "What is Clio?", "history": [], "conversation_id": "c1"}
    )


def test_ask_upstream_error_returns_502(client):
    with patch(
        "sophia_routes.rag_client.ask",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        response = client.post("/ask", json={"question": "What is Clio?"})

    assert response.status_code == 502
