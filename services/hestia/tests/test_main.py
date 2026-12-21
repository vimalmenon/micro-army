import asyncio
import logging
from datetime import date
from unittest.mock import AsyncMock, patch

import main
import retro
from fastapi.routing import APIRoute
from models import BlockedQuestionsRequest


def _mock_client():
    client = AsyncMock()
    client.get_backlog = AsyncMock(return_value=[])
    client.create_issue = AsyncMock(return_value={"identifier": "COM-999"})
    client.add_label = AsyncMock(return_value={"identifier": "COM-999"})
    client.add_comment = AsyncMock(return_value={"id": "c1"})
    client.update_issue = AsyncMock(return_value={"identifier": "COM-999"})
    return client


def test_create_daily_retro_story_asserts_title_label_description_comment_and_info_log(
    caplog,
):
    day = date.today()
    report = {
        "day": day.isoformat(),
        "groomed": 4,
        "completed": 3,
        "qa_pass": 2,
        "qa_fail": 1,
        "went_well": ["COM-1: Grooming clarified acceptance criteria"],
        "went_wrong": ["COM-2: QA failed first pass"],
    }
    client = _mock_client()

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            return await main.create_daily_retro_story(day=day, report=report)

    with caplog.at_level(logging.INFO, logger="retro"):
        result = asyncio.run(scenario())

    assert result["action"] == "created"
    assert result["identifier"] == "COM-999"
    assert result["description"] == main.build_retro_story_description(report)

    client.create_issue.assert_awaited_once()
    args, kwargs = client.create_issue.await_args
    title = args[0]
    description = kwargs["description"]
    assert title == f"Retro — {day.isoformat()}"
    assert title == f"Retro — {date.today().isoformat()}"
    assert "## Metrics" in description
    assert "- Groomed: 4" in description
    assert "- Completed: 3" in description
    assert "## What went well" in description
    assert "COM-1: Grooming clarified acceptance criteria" in description
    assert "## What went wrong" in description
    assert "COM-2: QA failed first pass" in description

    client.add_label.assert_awaited_once_with("COM-999", "retro:daily")
    assert retro.RETRO_LABEL == "retro:daily"

    client.add_comment.assert_awaited_once()
    comment_args, _ = client.add_comment.await_args
    assert comment_args[0] == "COM-999"
    assert comment_args[1] == f"Retro generated for {day.isoformat()}"
    assert any(
        record.levelno == logging.INFO
        and "retro story created for" in record.getMessage()
        for record in caplog.records
    )


def _blocked_questions_payload():
    return [
        {
            "id": "q1",
            "text": "Which lane?",
            "options": [
                {"label": "Frontend", "recommended": True},
                {"label": "Backend", "recommended": False},
            ],
            "allow_other": True,
            "asked_at": "2026-12-18T09:00:00Z",
            "asked_by": "oracle",
        }
    ]


def test_internal_post_story_questions_persists_single_kv_key_posts_comment_sets_blocked():
    payload = _blocked_questions_payload()
    stored = {"identifier": "COM-10"}
    set_specs = AsyncMock(return_value=stored)
    comment = AsyncMock()
    state = AsyncMock()

    with (
        patch.object(main.po, "set_story_specs", new=set_specs),
        patch.object(main, "add_comment", new=comment),
        patch.object(main, "update_state", new=state),
    ):
        result = asyncio.run(
            main.internal_post_story_questions(
                "COM-10", BlockedQuestionsRequest(questions=payload)
            )
        )

    assert result == stored
    set_specs.assert_awaited_once_with("COM-10", blocked_questions=payload)
    comment.assert_awaited_once()
    (identifier, text), kwargs = comment.await_args
    assert identifier == "COM-10"
    assert kwargs == {}
    assert "1. Which lane?" in text
    assert "1. Frontend (Recommended)" in text
    assert "2. Backend" in text
    assert "move the story back to Todo" in text
    state.assert_awaited_once_with("COM-10", "Blocked")


def test_internal_post_story_questions_logs_comment_and_state_failures(
    caplog,
):
    payload = _blocked_questions_payload()
    stored = {"identifier": "COM-10"}
    set_specs = AsyncMock(return_value=stored)
    comment = AsyncMock(side_effect=RuntimeError("comment down"))
    state = AsyncMock(side_effect=RuntimeError("state down"))

    with (
        patch.object(main.po, "set_story_specs", new=set_specs),
        patch.object(main, "add_comment", new=comment),
        patch.object(main, "update_state", new=state),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(
            main.internal_post_story_questions(
                "COM-10", BlockedQuestionsRequest(questions=payload)
            )
        )

    assert result == stored
    set_specs.assert_awaited_once_with("COM-10", blocked_questions=payload)
    errors = [
        record.getMessage()
        for record in caplog.records
        if record.name == "main" and record.levelno == logging.ERROR
    ]
    assert "failed to post clarification comment for COM-10: comment down" in errors
    assert (
        "failed to set COM-10 to Blocked after posting questions: state down" in errors
    )


def test_internal_post_story_questions_route_delegates_to_publish():
    route = next(
        route
        for route in main.app.routes
        if isinstance(route, APIRoute)
        and route.path == "/internal/stories/{id}/questions"
    )
    assert route.methods == {"POST"}
    assert route.tags == ["internal"]
    assert route.endpoint is main.internal_post_story_questions
    assert any(dep.dependency is main.require_internal for dep in route.dependencies)

    body = BlockedQuestionsRequest(questions=_blocked_questions_payload())
    stored = {"identifier": "COM-10"}
    publish = AsyncMock(return_value=stored)
    comment = AsyncMock()
    state = AsyncMock()
    with (
        patch.object(main, "publish_blocked_questions", new=publish),
        patch.object(main, "add_comment", new=comment),
        patch.object(main, "update_state", new=state),
    ):
        result = asyncio.run(main.internal_post_story_questions("COM-10", body))

    assert result == stored
    publish.assert_awaited_once_with("COM-10", body.questions)
    comment.assert_awaited_once()
    state.assert_awaited_once_with("COM-10", "Blocked")


def test_build_retro_report_degrades_when_mnemosyne_upstream_fails(caplog):
    get_issues = AsyncMock(side_effect=RuntimeError("mnemosyne issues down"))
    get_history = AsyncMock(side_effect=RuntimeError("mnemosyne history down"))

    with (
        patch.object(main.mnemosyne_client, "get_issues", new=get_issues),
        patch.object(main.mnemosyne_client, "get_issue_history", new=get_history),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["day"] == "2026-12-18"
    assert result["metrics"] == {
        "groomed": 0,
        "completed": 0,
        "qa_pass": 0,
        "qa_fail": 0,
        "qa_reviewer_present": 0,
        "qa_evidence_present": 0,
        "rework": 0,
        "rework_count": 0,
    }
    assert result["bullets"] == []
    assert result.get("qa_verdict", []) == []
    assert result.get("qa_reviewer", []) == []
    assert result.get("qa_evidence", []) == []
    assert "error" not in result
    get_issues.assert_awaited_once_with()
    get_history.assert_awaited_once_with()
    errors = [
        record.getMessage()
        for record in caplog.records
        if record.name == "main" and record.levelno == logging.ERROR
    ]
    assert (
        "failed to read Mnemosyne issues for retro report: mnemosyne issues down"
        in errors
    )
    assert (
        "failed to read Mnemosyne issue history for retro report: mnemosyne history down"
        in errors
    )
