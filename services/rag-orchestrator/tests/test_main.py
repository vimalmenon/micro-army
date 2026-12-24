from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


def test_health(client):
    assert client.get("/health").json() == {
        "status": "healthy",
        "service": "rag-orchestrator",
    }


def test_rag_answer_and_error(client):
    with patch(
        "main.rag.answer",
        new=AsyncMock(return_value={"answer": "a", "sources": [], "actions": []}),
    ):
        assert client.post("/rag/answer", json={"question": "q"}).status_code == 200
    with patch("main.rag.answer", new=AsyncMock(side_effect=UpstreamError("bad"))):
        assert client.post("/rag/answer", json={"question": "q"}).status_code == 502


def test_query_endpoint_and_error(client):
    mock_answer = AsyncMock(return_value={"answer": "a", "sources": [], "actions": []})
    with patch("main.rag.answer", new=mock_answer):
        response = client.post(
            "/query",
            json={
                "question": "q",
                "history": [{"question": "prev", "answer": "prior"}],
            },
        )
    assert response.status_code == 200
    assert response.json() == {"answer": "a", "sources": [], "actions": []}
    mock_answer.assert_awaited_once_with(
        "q", history=[{"question": "prev", "answer": "prior"}]
    )
    with patch("main.rag.answer", new=AsyncMock(side_effect=UpstreamError("bad"))):
        assert client.post("/query", json={"question": "q"}).status_code == 502


def test_ask_loads_and_persists(client):
    with (
        patch(
            "main.rag.answer",
            new=AsyncMock(return_value={"answer": "a", "sources": [], "actions": []}),
        ),
        patch(
            "main.conversation_store.get_conversation",
            new=AsyncMock(return_value=[{"question": "old", "answer": "old a"}]),
        ),
        patch(
            "main.conversation_store.append_turn",
            new=AsyncMock(return_value={"conversation_id": "c"}),
        ),
    ):
        response = client.post(
            "/rag/ask", json={"question": "q", "conversation_id": "c"}
        )
    assert response.json()["conversation_id"] == "c"


def test_other_routes(client):
    with patch(
        "main.log_rag.answer_logs",
        new=AsyncMock(return_value={"answer": "a", "sources": []}),
    ):
        assert client.post("/rag/ask-logs", json={"question": "q"}).status_code == 200
    with patch("main.conversation_store.list_threads", new=AsyncMock(return_value=[])):
        assert client.get("/rag/ask/threads").status_code == 200
    with patch("main.conversation_store.get_thread", new=AsyncMock(return_value=None)):
        assert client.get("/rag/ask/threads/x").status_code == 404
    with patch(
        "main.conversation_store.list_conversations", new=AsyncMock(return_value=[])
    ):
        assert client.get("/rag/ask/conversations").status_code == 200
    with patch(
        "main.conversation_store.get_conversation", new=AsyncMock(return_value=[])
    ):
        assert client.get("/rag/ask/conversations/x").status_code == 404
    with patch(
        "main.conversation_store.append_turn", new=AsyncMock(return_value={"id": "t"})
    ):
        assert (
            client.post(
                "/rag/conversations/turns", json={"question": "q", "answer": "a"}
            ).status_code
            == 200
        )
    with patch("main.pythia_client.generate_text", new=AsyncMock(return_value="text")):
        assert (
            client.post("/rag/generate-text", json={"prompt": "p"}).json()["text"]
            == "text"
        )
    with patch("main.pythia_client.generate", new=AsyncMock(return_value="text")):
        assert (
            client.post("/rag/generate", json={"question": "q", "context": "c"}).json()[
                "text"
            ]
            == "text"
        )
