"""Tests for the POST /ask-logs endpoint (admin-gated, Loki-backed)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import auth.dependencies
from athena_client import UpstreamError
from logql import build_logql


class TestAskLogs:
    def test_ask_logs_returns_answer_and_sources(self, client):
        lines = ["[ERROR] athena db timeout", "[ERROR] athena retry failed"]

        with (
            patch("log_rag.query_logs", new=AsyncMock(return_value=lines)),
            patch("log_rag.generate", new=AsyncMock(return_value="Synthesized answer")),
        ):
            resp = client.post("/ask-logs", json={"question": "what errors did athena hit?"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["answer"] == "Synthesized answer"
        expected_id = build_logql("what errors did athena hit?")
        assert data["sources"] == [{"id": expected_id, "title": "Loki (2 lines)"}]

    def test_ask_logs_no_lines_returns_graceful_answer(self, client):
        with patch("log_rag.query_logs", new=AsyncMock(return_value=[])):
            resp = client.post("/ask-logs", json={"question": "why did zorp fail?"})

        assert resp.status_code == 200
        data = resp.json()
        assert data["sources"][0]["title"] == "Loki (0 lines)"
        assert "matching log lines" in data["answer"].lower()

    def test_ask_logs_upstream_error_returns_502(self, client):
        with patch("log_rag.query_logs", new=AsyncMock(side_effect=UpstreamError("boom"))):
            resp = client.post("/ask-logs", json={"question": "what errors did athena hit?"})

        assert resp.status_code == 502


class TestAskLogsAuth:
    def _configure_cognito(self, monkeypatch):
        monkeypatch.setattr(auth.dependencies.settings, "cognito_user_pool_id", "pool-123")
        monkeypatch.setattr(auth.dependencies.settings, "cognito_app_client_id", "client-123")
        monkeypatch.setattr(auth.dependencies.settings, "cognito_admin_group_name", "Admin")

    def test_ask_logs_missing_token_returns_401(self, client, monkeypatch):
        self._configure_cognito(monkeypatch)
        resp = client.post("/ask-logs", json={"question": "what errors did athena hit?"})

        assert resp.status_code == 401

    def test_ask_logs_non_admin_token_returns_403(self, client, monkeypatch):
        self._configure_cognito(monkeypatch)
        claims = SimpleNamespace(cognito_groups=["Users"])

        with patch(
            "auth.dependencies.verifier.verify", new=AsyncMock(return_value=claims)
        ):
            resp = client.post(
                "/ask-logs",
                json={"question": "what errors did athena hit?"},
                headers={"Authorization": "Bearer faketoken"},
            )

        assert resp.status_code == 403

    def test_ask_logs_admin_token_is_allowed(self, client, monkeypatch):
        self._configure_cognito(monkeypatch)
        claims = SimpleNamespace(cognito_groups=["Admin"])

        with (
            patch("auth.dependencies.verifier.verify", new=AsyncMock(return_value=claims)),
            patch("log_rag.query_logs", new=AsyncMock(return_value=["[ERROR] boom"])),
            patch("log_rag.generate", new=AsyncMock(return_value="Synthesized answer")),
        ):
            resp = client.post(
                "/ask-logs",
                json={"question": "what errors did athena hit?"},
                headers={"Authorization": "Bearer faketoken"},
            )

        assert resp.status_code == 200
        assert resp.json()["answer"] == "Synthesized answer"
