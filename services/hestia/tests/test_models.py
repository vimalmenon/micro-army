import pytest
from models import AnswerRequest
from pydantic import ValidationError


@pytest.mark.parametrize(
    "payload",
    [{}, {"option_id": None, "text": None}, {"option_id": "", "text": " \t"}],
)
def test_answer_request_rejects_neither_field(payload):
    with pytest.raises(ValidationError):
        AnswerRequest(**payload)


def test_answer_request_rejects_both_fields():
    with pytest.raises(ValidationError):
        AnswerRequest(option_id="option-1", text="My answer")


@pytest.mark.parametrize("payload", [{}, {"text": " \t"}])
def test_answer_request_accepts_option_id_only(payload):
    answer = AnswerRequest(option_id="option-1", **payload)
    assert answer.option_id == "option-1"
    assert answer.text == payload.get("text")


def test_answer_request_accepts_text_only():
    answer = AnswerRequest(text="My answer")
    assert answer.option_id is None
    assert answer.text == "My answer"
