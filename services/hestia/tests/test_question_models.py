import pytest
from models import (
    AnswerPayload,
    BlockedQuestion,
    BlockedQuestionsPayload,
    BlockedQuestionsRequest,
    Question,
    QuestionAnswerPayload,
    QuestionOption,
    QuestionsRequest,
    StoryQuestionsRequest,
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


def test_blocked_questions_request_validates_questions_and_dumps_snake_case():
    body = {
        "questions": [
            {
                "id": "question-1",
                "text": "Which approach should we use?",
                "options": [],
                "allow_other": False,
                "asked_at": "2026-12-18T12:43:03Z",
                "asked_by": "agent-1",
            },
        ],
        "created_at": "2026-12-18T12:43:03Z",
        "updated_at": "2026-12-18T20:45:00+08:00",
    }

    request = BlockedQuestionsRequest.model_validate(body)

    assert isinstance(request.questions[0], BlockedQuestion)
    assert request.model_dump() == body


def test_blocked_questions_request_defaults_and_accepts_explicit_nulls():
    defaults = {"questions": [], "created_at": None, "updated_at": None}

    assert BlockedQuestionsRequest().model_dump() == defaults
    assert (
        BlockedQuestionsRequest(created_at=None, updated_at=None).model_dump()
        == defaults
    )


@pytest.mark.parametrize("field", ["created_at", "updated_at"])
def test_blocked_questions_request_rejects_non_iso_timestamps(field):
    with pytest.raises(ValidationError, match="must be an ISO 8601 timestamp") as exc:
        BlockedQuestionsRequest.model_validate({field: "not a timestamp"})

    assert exc.value.errors()[0]["loc"] == (field,)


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
    assert QuestionsRequest is BlockedQuestionsRequest
    assert StoryQuestionsRequest is BlockedQuestionsRequest
