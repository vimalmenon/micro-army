import pytest
from models import (
    AnswerPayload,
    BlockedQuestion,
    BlockedQuestionsPayload,
    Question,
    QuestionAnswerPayload,
    QuestionOption,
)
from pydantic import ValidationError


def test_blocked_question_fields_and_round_trip():
    item = {
        "id": "question-1",
        "text": "Which approach should we use?",
        "options": [
            {"label": "Do X", "recommended": True},
            {"label": "Do Y", "recommended": False},
        ],
        "allow_other": True,
        "asked_at": "2026-12-18T12:43:03Z",
        "asked_by": "agent-1",
    }
    question = BlockedQuestion.model_validate(item)

    assert question.id == item["id"]
    assert question.text == item["text"]
    assert question.options == [
        QuestionOption(label="Do X", recommended=True),
        QuestionOption(label="Do Y", recommended=False),
    ]
    assert question.allow_other is True
    assert question.asked_at == item["asked_at"]
    assert question.asked_by == item["asked_by"]
    assert question.model_dump() == item

    document = {"blocked_questions": [item]}
    payload = BlockedQuestionsPayload.model_validate(document)
    assert payload.model_dump() == document
    assert (
        BlockedQuestionsPayload.model_validate_json(payload.model_dump_json()) == payload
    )


def test_question_option_requires_label_with_default_recommended_false():
    assert QuestionOption(label="Do X").recommended is False
    with pytest.raises(ValidationError):
        QuestionOption.model_validate({})


def test_blocked_question_defaults_allow_other_true_and_empty_options():
    question = BlockedQuestion.model_validate(
        {
            "id": "question-1",
            "text": "What should we do?",
            "asked_at": "2026-12-18T12:43:03Z",
            "asked_by": "agent-1",
        }
    )
    assert question.allow_other is True
    assert question.options == []


def test_answer_payload_accepts_option_id_or_free_text():
    selected = AnswerPayload(option_id="opt-1")
    assert selected.option_id == "opt-1"
    assert selected.free_text is None
    assert AnswerPayload(free_text="Because ...").free_text == "Because ..."
    assert AnswerPayload(text="alias text").free_text == "alias text"
    assert AnswerPayload.model_validate({"text": "..."}).free_text == "..."
    assert AnswerPayload.model_validate({"answer": "yes"}).free_text == "yes"

    both = AnswerPayload(option_id="opt-1", free_text="extra")
    assert both.model_dump() == {"option_id": "opt-1", "free_text": "extra"}


def test_answer_payload_requires_option_id_or_non_empty_free_text():
    with pytest.raises(ValidationError):
        AnswerPayload()
    with pytest.raises(ValidationError):
        AnswerPayload(free_text="   ")


def test_question_model_aliases_expose_canonical_classes():
    assert Question is BlockedQuestion
    assert QuestionAnswerPayload is AnswerPayload
