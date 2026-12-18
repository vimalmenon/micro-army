import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, patch

import main
from models import BlockedQuestion, BlockedQuestionsRequest, QuestionOption


def _payload():
    return BlockedQuestionsRequest(
        questions=[
            BlockedQuestion(
                id="q1",
                text="Which lane should take this?",
                options=[QuestionOption(label="Frontend", recommended=True)],
                allow_other=True,
                asked_at="2026-12-18T09:00:00+00:00",
                asked_by="oracle",
            )
        ]
    )


def _run(payload, *, helper=None, comment=None, state=None):
    publish = helper or AsyncMock(
        return_value={"identifier": "COM-10", "persisted": True}
    )
    add_comment = comment or AsyncMock(return_value={})
    update_state = state or AsyncMock(return_value={})
    with (
        patch.object(main, "publish_blocked_questions", new=publish),
        patch.object(main, "add_comment", new=add_comment),
        patch.object(main, "update_state", new=update_state),
    ):
        result = asyncio.run(main.internal_post_story_questions("COM-10", payload))
    return result, publish, add_comment, update_state


def test_post_story_questions_route_registered_as_async_handler():
    route = next(
        route
        for route in main.app.routes
        if getattr(route, "path", None) == "/internal/stories/{id}/questions"
    )

    assert "POST" in route.methods
    assert inspect.iscoroutinefunction(main.internal_post_story_questions)
    assert inspect.iscoroutinefunction(route.endpoint)


def test_handler_delegates_helper_then_posts_comment_and_blocks_story():
    payload = _payload()

    result, publish, add_comment, update_state = _run(payload)

    assert result == {"identifier": "COM-10", "persisted": True}
    publish.assert_awaited_once()
    args, _ = publish.await_args
    assert args[0] == "COM-10"
    assert args[1] == payload.questions
    add_comment.assert_awaited_once()
    comment_args, _ = add_comment.await_args
    assert comment_args[0] == "COM-10"
    assert "Which lane should take this?" in comment_args[1]
    assert "1. " in comment_args[1]
    assert "Frontend" in comment_args[1]
    update_state.assert_awaited_once_with("COM-10", "Blocked")


def test_comment_failure_logs_error_keeps_questions_and_still_sets_blocked(caplog):
    payload = _payload()

    with caplog.at_level(logging.ERROR, logger="main"):
        result, _, comment, update_state = _run(
            payload, comment=AsyncMock(side_effect=RuntimeError("comment down"))
        )

    assert result == {"identifier": "COM-10", "persisted": True}
    comment.assert_awaited_once()
    update_state.assert_awaited_once_with("COM-10", "Blocked")
    assert any(
        record.levelno == logging.ERROR
        and "failed to post clarification comment for COM-10" in record.getMessage()
        and "comment down" in record.getMessage()
        for record in caplog.records
    )


def test_state_failure_logs_error_keeps_questions_and_still_posts_comment(caplog):
    payload = _payload()

    with caplog.at_level(logging.ERROR, logger="main"):
        result, _, comment, _ = _run(
            payload, state=AsyncMock(side_effect=RuntimeError("state down"))
        )

    assert result == {"identifier": "COM-10", "persisted": True}
    comment.assert_awaited_once()
    assert any(
        record.levelno == logging.ERROR
        and "failed to set COM-10 to Blocked after posting questions"
        in record.getMessage()
        and "state down" in record.getMessage()
        for record in caplog.records
    )
