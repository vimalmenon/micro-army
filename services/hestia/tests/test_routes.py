"""Tests for Hestia routes."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import main
import pytest
from config import settings
from pydantic import ValidationError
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


def test_cors_preflight_allows_correlation_id_header(client):
    """The admin SPA sends X-Correlation-ID on every request.

    Without it in allow_headers every preflight is rejected with 400, so the
    browser discards the response and every admin page fails with a CORS error.
    """
    resp = client.options(
        "/po/board",
        headers={
            "Origin": "https://admin.completeautomate.com",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": (
                "authorization,content-type,x-correlation-id"
            ),
        },
    )
    assert resp.status_code == 200
    allowed = resp.headers["access-control-allow-headers"].lower()
    assert "x-correlation-id" in allowed


def test_cors_exposes_correlation_id_header(client):
    """The SPA reads the echoed correlation ID to show it in error states."""
    resp = client.get(
        "/health", headers={"Origin": "https://admin.completeautomate.com"}
    )
    assert "X-Correlation-ID" in resp.headers.get(
        "access-control-expose-headers", ""
    )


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
        with (
            patch("src.main.httpx.AsyncClient") as mock_http,
            patch(
                "src.main.po.persist_lead_stage_transition",
                new_callable=AsyncMock,
                return_value={"stage": "contacted", "state": "contacted"},
            ) as persist,
        ):
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=MagicMock(
                    status_code=200, json=lambda: {"id": "lead-1", "state": "discovery"}
                )
            )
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
            assert data["stage"] == "contacted"
            persist.assert_awaited_once()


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


def _answer_test_question(qid: str, text: str = "Which lane should take this?") -> dict:
    return {
        "id": qid,
        "text": text,
        "options": [{"label": "Frontend", "recommended": True}],
        "allow_other": True,
        "asked_at": "2026-12-18T09:00:00+00:00",
        "asked_by": "oracle",
    }


def _answer_specs(questions: list[dict]) -> dict:
    return {
        "acceptance_criteria": "Keep criteria",
        "blocked_questions": questions,
        "created_at": "2026-12-18T09:00:00+00:00",
    }


def _run_answer(identifier: str, qid: str, body: AnswerPayload, *, specs: dict):
    get_item = AsyncMock(return_value=specs)
    put_item = AsyncMock(return_value={})
    add_comment = AsyncMock(return_value={})
    update_state = AsyncMock(return_value={})
    with (
        patch.object(main.clio_client, "get_item_strict", new=get_item),
        patch.object(main.clio_client, "put_item", new=put_item),
        patch.object(main, "add_comment", new=add_comment),
        patch.object(main, "update_state", new=update_state),
    ):
        result = asyncio.run(main.answer_blocked_question(identifier, qid, body))
    return result, put_item, add_comment, update_state


class TestBlockedQuestionAnswers:
    def test_option_id_answer_appends_comment(self):
        result, _, add_comment, update_state = _run_answer(
            "COM-10",
            "q1",
            AnswerPayload(option_id="Frontend"),
            specs=_answer_specs(
                [_answer_test_question("q1"), _answer_test_question("q2")]
            ),
        )

        assert result == {
            "identifier": "COM-10",
            "question_id": "q1",
            "remaining": 1,
            "state_changed": False,
        }
        add_comment.assert_awaited_once_with(
            "COM-10",
            "Answer to blocked question q1 (Which lane should take this?): Frontend",
        )
        update_state.assert_not_awaited()

    def test_free_text_answer_appends_comment(self):
        result, _, add_comment, update_state = _run_answer(
            "COM-10",
            "q1",
            AnswerPayload(free_text="  Use the existing flow  "),
            specs=_answer_specs(
                [_answer_test_question("q1"), _answer_test_question("q2")]
            ),
        )

        assert result["remaining"] == 1
        assert result["state_changed"] is False
        add_comment.assert_awaited_once_with(
            "COM-10",
            "Answer to blocked question q1 (Which lane should take this?): Use the existing flow",
        )
        update_state.assert_not_awaited()

    def test_answer_removes_question_from_blocked_questions(self):
        remaining_question = _answer_test_question("q2", "Which screen is affected?")
        result, put_item, _, _ = _run_answer(
            "COM-10",
            "q1",
            AnswerPayload(option_id="Frontend"),
            specs=_answer_specs([_answer_test_question("q1"), remaining_question]),
        )

        assert result["remaining"] == 1
        put_item.assert_awaited_once()
        args, kwargs = put_item.await_args
        assert args == ("po", "specs:COM-10")
        assert kwargs["blocked_questions"] == [remaining_question]
        assert [question["id"] for question in kwargs["blocked_questions"]] == ["q2"]
        assert kwargs["acceptance_criteria"] == "Keep criteria"

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"option_id": None, "free_text": None},
            {"option_id": None, "free_text": "   "},
        ],
    )
    def test_answer_without_option_or_text_fails_validation(self, payload):
        with pytest.raises(ValidationError, match="Either option_id or free text"):
            AnswerPayload(**payload)

    @pytest.mark.parametrize("payload", [{}, {"option_id": None, "text": "  "}])
    def test_answer_route_rejects_missing_option_and_text(
        self, client, monkeypatch, payload
    ):
        monkeypatch.setattr(settings, "api_key", "internal-secret")
        resp = client.post(
            "/internal/stories/COM-10/questions/q1/answer",
            json=payload,
            headers={"X-API-Key": "internal-secret"},
        )

        assert resp.status_code == 422
        assert "Exactly one of option_id or text must be provided" in resp.text
