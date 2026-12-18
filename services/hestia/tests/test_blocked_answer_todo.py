import asyncio
import logging
from datetime import datetime
from unittest.mock import AsyncMock, patch

import main
from models import AnswerPayload


def _question(qid: str):
    return {
        "id": qid,
        "text": f"Question {qid}?",
        "options": [{"label": "Yes", "recommended": True}],
        "allow_other": True,
        "asked_at": "2026-12-18T09:00:00+00:00",
        "asked_by": "oracle",
    }


def _specs(questions):
    return {
        "acceptance_criteria": "Keep me",
        "blocked_questions": questions,
        "created_at": "2026-12-18T09:00:00+00:00",
    }


def _run(identifier, qid, body, *, specs, put=None, comment=None, state=None):
    get_item = AsyncMock(return_value=specs)
    put_item = put or AsyncMock(return_value={})
    add_comment = comment or AsyncMock(return_value={})
    update_state = state or AsyncMock(return_value={})
    with (
        patch.object(main.clio_client, "get_item_strict", new=get_item),
        patch.object(main.clio_client, "put_item", new=put_item),
        patch.object(main, "add_comment", new=add_comment),
        patch.object(main, "update_state", new=update_state),
    ):
        result = asyncio.run(main.answer_blocked_question(identifier, qid, body))
    return result, put_item, add_comment, update_state


def test_last_blocked_question_sets_state_to_todo():
    result, put_item, add_comment, update_state = _run(
        "COM-10",
        "q1",
        AnswerPayload(option_id="Yes"),
        specs=_specs([_question("q1")]),
    )

    assert result["remaining"] == 0
    assert result["state_changed"] is True
    put_item.assert_awaited_once()
    args, kwargs = put_item.await_args
    assert args == ("po", "specs:COM-10")
    assert kwargs["blocked_questions"] == []
    assert kwargs["acceptance_criteria"] == "Keep me"
    assert datetime.fromisoformat(kwargs["updated_at"]).tzinfo is not None
    add_comment.assert_awaited_once()
    update_state.assert_awaited_once_with("COM-10", "Todo")


def test_remaining_blocked_questions_leave_state_unchanged():
    result, put_item, add_comment, update_state = _run(
        "COM-10",
        "q1",
        AnswerPayload(free_text="Try the other lane"),
        specs=_specs([_question("q1"), _question("q2")]),
    )

    assert result["remaining"] == 1
    assert result["state_changed"] is False
    _, kwargs = put_item.await_args
    assert kwargs["blocked_questions"] == [_question("q2")]
    add_comment.assert_awaited_once()
    update_state.assert_not_awaited()


def test_optional_comment_failure_logs_error_and_does_not_raise(caplog):
    with caplog.at_level(logging.ERROR, logger="main"):
        result, _, _, update_state = _run(
            "COM-10",
            "q1",
            AnswerPayload(option_id="Yes"),
            specs=_specs([_question("q1")]),
            comment=AsyncMock(side_effect=RuntimeError("comment down")),
        )

    assert result["state_changed"] is True
    update_state.assert_awaited_once_with("COM-10", "Todo")
    assert any(
        record.levelno == logging.ERROR
        and "failed to append answer comment" in record.getMessage()
        and "comment down" in record.getMessage()
        for record in caplog.records
    )


def test_optional_state_and_specs_failures_log_error_and_do_not_raise(caplog):
    with caplog.at_level(logging.ERROR, logger="main"):
        result, _, _, _ = _run(
            "COM-10",
            "q1",
            AnswerPayload(option_id="Yes"),
            specs=_specs([_question("q1")]),
            state=AsyncMock(side_effect=RuntimeError("state down")),
        )

    assert result["state_changed"] is False
    assert any(
        record.levelno == logging.ERROR
        and "failed to set COM-10 to Todo" in record.getMessage()
        and "state down" in record.getMessage()
        for record in caplog.records
    )

    with caplog.at_level(logging.ERROR, logger="main"):
        result, _, _, update_state = _run(
            "COM-10",
            "q1",
            AnswerPayload(option_id="Yes"),
            specs=_specs([_question("q1")]),
            put=AsyncMock(side_effect=RuntimeError("kv down")),
        )

    assert result["state_changed"] is False
    update_state.assert_not_awaited()
    assert any(
        record.levelno == logging.ERROR
        and "failed to persist answer" in record.getMessage()
        and "kv down" in record.getMessage()
        for record in caplog.records
    )

    with caplog.at_level(logging.ERROR, logger="main"):
        get_item = AsyncMock(side_effect=RuntimeError("read down"))
        with (
            patch.object(main.clio_client, "get_item_strict", new=get_item),
            patch.object(main.clio_client, "put_item", new=AsyncMock()),
            patch.object(main, "add_comment", new=AsyncMock()),
            patch.object(main, "update_state", new=AsyncMock()),
        ):
            result = asyncio.run(
                main.answer_blocked_question(
                    "COM-10", "q1", AnswerPayload(option_id="Yes")
                )
            )

    assert result["error"] == "specs_unavailable"
    assert result["state_changed"] is False
    assert any(
        record.levelno == logging.ERROR
        and "failed to load specs for COM-10" in record.getMessage()
        and "read down" in record.getMessage()
        for record in caplog.records
    )


def test_answer_appends_comment_body_removes_question_persists_iso_timestamp_and_logs_info(caplog):
    with caplog.at_level(logging.INFO, logger="main"):
        result, put_item, add_comment, _ = _run(
            "COM-10",
            "q1",
            AnswerPayload(option_id="Yes"),
            specs=_specs([_question("q1"), _question("q2")]),
        )

    assert result["remaining"] == 1
    put_item.assert_awaited_once()
    args, kwargs = put_item.await_args
    assert args == ("po", "specs:COM-10")
    assert kwargs["blocked_questions"] == [_question("q2")]
    assert kwargs["acceptance_criteria"] == "Keep me"
    assert datetime.fromisoformat(kwargs["updated_at"]).tzinfo is not None
    add_comment.assert_awaited_once_with(
        "COM-10", "Answer to blocked question q1 (Question q1?): Yes"
    )
    assert "Yes" in add_comment.await_args.args[1]
    assert any(
        record.levelno == logging.INFO
        and record.getMessage() == "answered blocked question q1 on COM-10; 1 remaining"
        for record in caplog.records
    )
