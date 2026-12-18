import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
import po
from models import BlockedQuestion, QuestionOption


def _dict_question(qid="q1"):
    return {
        "id": qid,
        "text": "Which lane?",
        "options": [{"label": "Frontend", "recommended": True}],
        "allow_other": True,
        "asked_at": "2026-12-18T09:00:00+00:00",
        "asked_by": "oracle",
    }


def _model_question():
    return BlockedQuestion(
        id="q2",
        text="Ship now?",
        options=[QuestionOption(label="Yes", recommended=True)],
        allow_other=True,
        asked_at="2026-12-18T10:00:00+00:00",
        asked_by="oracle",
    )


def test_build_blocked_questions_payload_normalises_models_and_dicts():
    payload = main.build_blocked_questions_payload(
        [_model_question(), _dict_question()]
    )

    assert payload == [
        {
            "id": "q2",
            "text": "Ship now?",
            "options": [{"label": "Yes", "recommended": True}],
            "allow_other": True,
            "asked_at": "2026-12-18T10:00:00+00:00",
            "asked_by": "oracle",
        },
        _dict_question(),
    ]


def test_publish_blocked_questions_writes_payload_and_logs_info(caplog):
    payload = [_dict_question()]
    set_specs = AsyncMock(return_value={"identifier": "COM-10"})

    with patch.object(main.po, "set_story_specs", new=set_specs):
        with caplog.at_level(logging.INFO, logger="main"):
            result = asyncio.run(main.publish_blocked_questions("COM-10", payload))

    assert result == {"identifier": "COM-10"}
    set_specs.assert_awaited_once()
    args, kwargs = set_specs.await_args
    assert args == ("COM-10",)
    assert kwargs == {"blocked_questions": payload}
    assert any(
        record.levelno == logging.INFO
        and "stored 1 blocked questions for COM-10" in record.getMessage()
        for record in caplog.records
    )


def test_publish_blocked_questions_persists_under_single_specs_key():
    payload = [_dict_question()]
    update_fields = AsyncMock(side_effect=lambda app, key, fields, **kw: fields)

    with patch.object(po, "update_item_fields", new=update_fields):
        asyncio.run(
            main.publish_blocked_questions(
                "COM-10",
                payload,
            )
        )

    update_fields.assert_awaited_once()
    args, _ = update_fields.await_args
    assert args[0] == "po"
    assert args[1] == "specs:COM-10"
    assert args[2]["blocked_questions"] == payload


def test_publish_blocked_questions_handles_empty_list(caplog):
    set_specs = AsyncMock(return_value={"identifier": "COM-10"})

    with patch.object(main.po, "set_story_specs", new=set_specs):
        with caplog.at_level(logging.INFO, logger="main"):
            asyncio.run(main.publish_blocked_questions("COM-10", []))

    _, kwargs = set_specs.await_args
    assert kwargs == {"blocked_questions": []}
    assert any(
        record.levelno == logging.INFO
        and "stored 0 blocked questions for COM-10" in record.getMessage()
        for record in caplog.records
    )
