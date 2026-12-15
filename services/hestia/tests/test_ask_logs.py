"""Tests for the POST /ask-logs endpoint."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import auth.dependencies
from athena_client import UpstreamError

RESULT = {
    "answer": "Synthesized answer",
    "sources": [{"id": "q", "title": "Loki (2 lines)"}],
}


def test_ask_logs_returns_answer_and_sources(client):
    with patch(
        "sophia_routes.rag_client.ask_logs", new=AsyncMock(return_value=RESULT)
    ) as ask_logs:
        response = client.post("/ask-logs", json={"question": "what errors?"})

    assert response.status_code == 200
    assert response.json()["answer"] == "Synthesized answer"
    ask_logs.assert_awaited_once_with("what errors?")


def test_ask_logs_upstream_error_returns_502(client):
    with patch(
        "sophia_routes.rag_client.ask_logs",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        response = client.post("/ask-logs", json={"question": "what errors?"})

    assert response.status_code == 502


class TestAskLogsAuth:
    def _configure_cognito(self, monkeypatch):
        monkeypatch.setattr(
            auth.dependencies.settings, "cognito_user_pool_id", "pool-123"
        )
        monkeypatch.setattr(
            auth.dependencies.settings, "cognito_app_client_id", "client-123"
        )
        monkeypatch.setattr(
            auth.dependencies.settings, "cognito_admin_group_name", "Admin"
        )

    def test_ask_logs_missing_token_returns_401(self, client, monkeypatch):
        self._configure_cognito(monkeypatch)
        assert client.post("/ask-logs", json={"question": "errors"}).status_code == 401

    def test_ask_logs_non_admin_token_returns_403(self, client, monkeypatch):
        self._configure_cognito(monkeypatch)
        claims = SimpleNamespace(cognito_groups=["Users"])
        with patch(
            "auth.dependencies.verifier.verify", new=AsyncMock(return_value=claims)
        ):
            response = client.post(
                "/ask-logs",
                json={"question": "errors"},
                headers={"Authorization": "Bearer faketoken"},
            )
        assert response.status_code == 403

    def test_ask_logs_admin_token_is_allowed(self, client, monkeypatch):
        self._configure_cognito(monkeypatch)
        claims = SimpleNamespace(cognito_groups=["Admin"])
        with (
            patch(
                "auth.dependencies.verifier.verify", new=AsyncMock(return_value=claims)
            ),
            patch(
                "sophia_routes.rag_client.ask_logs", new=AsyncMock(return_value=RESULT)
            ),
        ):
            response = client.post(
                "/ask-logs",
                json={"question": "errors"},
                headers={"Authorization": "Bearer faketoken"},
            )
        assert response.status_code == 200
