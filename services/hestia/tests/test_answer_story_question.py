import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import models
from src import main


def test_answer_story_question_appends_comment_removes_question_persists_iso_updated_at_and_logs():
    q2 = {"id": "q2", "text": "Which UI?"}
    earlier = {"body": "earlier"}
    item = {
        "id": "specs:COM-1",
        "app": "po",
        "acceptance_criteria": "keep",
        "blocked_questions": [{"id": "q1", "text": "Which lane?"}, q2],
        "comments": [earlier],
    }
    with (
        patch.object(main.clio_client, "get_item", AsyncMock(return_value=item)) as get,
        patch.object(main.clio_client, "put_item", AsyncMock(return_value=item)) as put,
        patch.object(main.logger, "info") as log_info,
    ):
        result = asyncio.run(
            main.answer_story_question(
                "COM-1", "q1", models.AnswerRequest(option_id="opt-1")
            )
        )

    get.assert_awaited_once_with("po", "specs:COM-1")
    put.assert_awaited_once()
    assert put.await_args.args == ("po", "specs:COM-1")
    fields = put.await_args.kwargs
    assert fields["blocked_questions"] == [q2]
    assert fields["acceptance_criteria"] == "keep"
    assert {"app", "id"}.isdisjoint(fields)
    assert datetime.fromisoformat(fields["updated_at"]).tzinfo is not None
    assert len(fields["comments"]) == 2
    assert fields["comments"][0] == earlier
    comment = fields["comments"][-1]
    assert "q1" in comment["body"] and "opt-1" in comment["body"]
    assert comment["question_id"] == "q1"
    assert comment["option_id"] == "opt-1"
    assert comment["created_at"] == fields["updated_at"]
    log_info.assert_called_once()
    message, *args = log_info.call_args.args
    assert "recorded answer for story COM-1 question q1" in (message % tuple(args))
    assert result == {
        "identifier": "COM-1",
        "question_id": "q1",
        "blocked_questions": [q2],
        "comments": fields["comments"],
        "updated_at": fields["updated_at"],
    }


def test_answer_story_question_accepts_free_text_and_removes_question():
    item = {"blocked_questions": [{"id": "q1", "text": "Which lane?"}]}
    with (
        patch.object(main.clio_client, "get_item", AsyncMock(return_value=item)),
        patch.object(main.clio_client, "put_item", AsyncMock(return_value=item)) as put,
    ):
        result = asyncio.run(
            main.answer_story_question(
                "COM-1", "q1", models.AnswerRequest(text="Use mac3 lane")
            )
        )

    put.assert_awaited_once()
    assert result["blocked_questions"] == put.await_args.kwargs["blocked_questions"] == []
    comment = put.await_args.kwargs["comments"][-1]
    assert comment["text"] == "Use mac3 lane"
    assert "Use mac3 lane" in comment["body"]


def test_answer_story_question_404_when_story_or_question_missing():
    body = models.AnswerRequest(option_id="opt-1")
    for item, detail in (
        (None, "story not found"),
        ({"blocked_questions": [{"id": "q2"}]}, "question not found"),
    ):
        with (
            patch.object(main.clio_client, "get_item", AsyncMock(return_value=item)),
            patch.object(main.clio_client, "put_item", AsyncMock()) as put,
            pytest.raises(HTTPException) as exc_info,
        ):
            asyncio.run(main.answer_story_question("COM-1", "q1", body))

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == detail
        put.assert_not_awaited()


def test_answer_request_requires_exactly_one_of_option_id_or_text():
    with pytest.raises(ValidationError):
        models.AnswerRequest()
    with pytest.raises(ValidationError):
        models.AnswerRequest(option_id="a", text="b")
    assert models.AnswerRequest(option_id="a").option_id == "a"
    assert models.AnswerRequest(text="b").text == "b"


def test_internal_answer_story_question_route_returns_422_when_fields_missing(
    client, headers, monkeypatch
):
    monkeypatch.setattr(main.settings, "api_key", headers["X-API-Key"])
    path = "/internal/stories/COM-1/questions/q1/answer"
    item = {"blocked_questions": [{"id": "q1", "text": "Which lane?"}]}
    with (
        patch.object(main.clio_client, "get_item", AsyncMock(return_value=item)) as get,
        patch.object(main.clio_client, "put_item", AsyncMock(return_value=item)) as put,
    ):
        assert client.post(path, headers=headers, json={}).status_code == 422
        both = client.post(path, headers=headers, json={"option_id": "a", "text": "b"})
        assert both.status_code == 422
        get.assert_not_awaited()
        put.assert_not_awaited()

        response = client.post(path, headers=headers, json={"option_id": "opt-1"})

    assert response.status_code == 200
    result = response.json()
    assert result["identifier"] == "COM-1"
    assert result["question_id"] == "q1"
    assert result["updated_at"] == put.await_args.kwargs["updated_at"]
