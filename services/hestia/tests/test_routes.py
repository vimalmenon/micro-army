"""Tests for Hestia routes."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.main import answer_blocked_question
from src.models import AnswerPayload

from .conftest import SAMPLE_MESSAGE


class TestHealth:
    def test_health_returns_ok(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "healthy"
        assert data["service"] == "hestia"

    def test_health_no_auth(self, client):
        """Health endpoint should work without API key."""
        resp = client.get("/health")
        assert resp.status_code == 200


def test_cors_preflight_allows_migrated_post_routes(client):
    resp = client.options(
        "/ask",
        headers={
            "Origin": "https://admin.completeautomate.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert resp.status_code == 200
    assert (
        resp.headers["access-control-allow-origin"]
        == "https://admin.completeautomate.com"
    )
    assert "POST" in resp.headers["access-control-allow-methods"]


class TestAuth:
    def test_no_token_returns_401(self, client, _cognito_configured):
        resp = client.get("/messages")
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Not authenticated"

    def test_non_admin_returns_403(self, client, non_admin_headers):
        resp = client.get("/messages", headers=non_admin_headers)
        assert resp.status_code == 403

    def test_admin_allowed(self, client, admin_headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"items": [], "count": 0}
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/messages", headers=admin_headers)
            assert resp.status_code == 200


class TestMessages:
    def test_list_messages_empty(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"items": [], "count": 0}
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/messages", headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["count"] == 0
            assert data["messages"] == []

    def test_list_messages_with_items(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            items = [SAMPLE_MESSAGE]
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"items": items, "count": 1}
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/messages", headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["count"] == 1
            assert data["messages"][0]["id"] == "msg-123"
            assert data["messages"][0]["name"] == "John Doe"

    def test_list_messages_upstream_error(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 502
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/messages", headers=headers)
            assert resp.status_code == 502

    def test_get_message_found(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"item": SAMPLE_MESSAGE}
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/messages/msg-123", headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["id"] == "msg-123"
            assert data["email"] == "john@example.com"

    def test_get_message_not_found(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 404
            mock_resp.json.return_value = {}
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/messages/nonexistent", headers=headers)
            assert resp.status_code == 404
            assert resp.json()["detail"] == "Message not found"

    def test_mark_read(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_http.return_value.__aenter__.return_value.put = AsyncMock(
                return_value=mock_resp
            )

            resp = client.patch("/messages/msg-123/read", headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["id"] == "msg-123"
            assert data["read"] is True

    def test_delete_message(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_http.return_value.__aenter__.return_value.delete = AsyncMock(
                return_value=mock_resp
            )

            resp = client.delete("/messages/msg-123", headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["id"] == "msg-123"

    def test_delete_message_not_found(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 404
            mock_http.return_value.__aenter__.return_value.delete = AsyncMock(
                return_value=mock_resp
            )

            resp = client.delete("/messages/nonexistent", headers=headers)
            assert resp.status_code == 404


class TestLeads:
    def test_list_leads(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"leads": [], "count": 0}
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/leads", headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["count"] == 0

    def test_get_lead(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"id": "lead-1", "name": "Test Lead"}
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/leads/lead-1", headers=headers)
            assert resp.status_code == 200
            assert resp.json()["id"] == "lead-1"

    def test_get_lead_score(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "lead_id": "lead-1",
                "score": 9,
                "factors": [
                    {
                        "factor": "Fit",
                        "weight": 4.0,
                        "rationale": "Clear automation need",
                    }
                ],
                "has_breakdown": True,
            }
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            resp = client.get("/leads/lead-1/score", headers=headers)
            assert resp.status_code == 200
            assert resp.json()["score"] == 9
            assert resp.json()["factors"][0]["factor"] == "Fit"

    def test_update_lead_state(self, client, headers):
        with patch("src.main.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "success": True,
                "lead_id": "lead-1",
                "state": "contacted",
            }
            mock_http.return_value.__aenter__.return_value.patch = AsyncMock(
                return_value=mock_resp
            )

            resp = client.patch(
                "/leads/lead-1", json={"state": "contacted"}, headers=headers
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["success"] is True
            assert data["state"] == "contacted"


def _blocked_question(qid):
    return {
        "id": qid,
        "text": f"Question {qid}?",
        "options": [{"label": "Yes", "recommended": True}],
        "allow_other": True,
        "asked_at": "2026-12-18T09:00:00+00:00",
        "asked_by": "oracle",
    }


def test_other_blocked_questions_remaining_leaves_state_unchanged():
    q1 = _blocked_question("q1")
    q2 = _blocked_question("q2")
    specs = {"blocked_questions": [q1, q2], "acceptance_criteria": "criteria"}
    get_item = AsyncMock(return_value=specs)
    put_item = AsyncMock(return_value={})
    add_comment = AsyncMock(return_value={})
    update_state = AsyncMock(return_value={})
    with (
        patch("src.main.clio_client.get_item_strict", new=get_item),
        patch("src.main.clio_client.put_item", new=put_item),
        patch("src.main.add_comment", new=add_comment),
        patch("src.main.update_state", new=update_state),
    ):
        result = asyncio.run(
            answer_blocked_question("COM-10", "q1", AnswerPayload(option_id="opt1"))
        )

    assert result["remaining"] == 1
    assert result["state_changed"] is False
    update_state.assert_not_awaited()
    _, kwargs = put_item.await_args
    assert kwargs["blocked_questions"] == [q2]
    assert kwargs["acceptance_criteria"] == "criteria"
    assert datetime.fromisoformat(kwargs["updated_at"]).tzinfo is not None
    assert datetime.fromisoformat(
        kwargs["updated_at"]
    ).utcoffset() == timezone.utc.utcoffset(
        datetime.fromisoformat(kwargs["updated_at"])
    )
    add_comment.assert_awaited_once()


def test_last_blocked_question_transitions_state_to_todo():
    q1 = _blocked_question("q1")
    specs = {"blocked_questions": [q1], "acceptance_criteria": "criteria"}
    get_item = AsyncMock(return_value=specs)
    put_item = AsyncMock(return_value={})
    add_comment = AsyncMock(return_value={})
    update_state = AsyncMock(return_value={})
    with (
        patch("src.main.clio_client.get_item_strict", new=get_item),
        patch("src.main.clio_client.put_item", new=put_item),
        patch("src.main.add_comment", new=add_comment),
        patch("src.main.update_state", new=update_state),
    ):
        result = asyncio.run(
            answer_blocked_question("COM-10", "q1", AnswerPayload(free_text="Ship it"))
        )

    assert result["remaining"] == 0
    assert result["state_changed"] is True
    update_state.assert_awaited_once_with("COM-10", "Todo")
    _, kwargs = put_item.await_args
    assert kwargs["blocked_questions"] == []
    add_comment.assert_awaited_once()
    assert "Ship it" in add_comment.await_args.args[1]
