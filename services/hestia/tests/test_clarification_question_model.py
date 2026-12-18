import inspect

import pytest

from grooming import (
    build_clarification_question_model,
    build_structured_clarification_question,
)
from models import ClarificationQuestion, QuestionOption


def test_model_fields_and_renderer_text():
    question = ClarificationQuestion(
        question="Which scope?", options=[{"label": "Minimal"}]
    )

    assert question.model_dump() == {
        "question": "Which scope?",
        "options": [{"label": "Minimal", "recommended": False}],
        "allow_other": True,
        "recommended": None,
    }
    assert question.text == question.question
    assert isinstance(question.options[0], QuestionOption)


def test_helper_contract_and_alias():
    helper = build_structured_clarification_question

    assert helper.__module__ == "grooming"
    assert helper.__qualname__ == helper.__name__
    assert helper.__doc__ and helper.__doc__.strip()
    assert inspect.signature(helper).return_annotation is ClarificationQuestion
    assert build_clarification_question_model is helper


@pytest.mark.parametrize(
    "preferred", [{"label": "Five", "recommended": True}, ("Five", True)]
)
def test_flagged_option_is_first_and_options_are_capped(preferred):
    options = ["One", "Two", "Three", "Four", preferred, "Six", "Seven"]

    result = build_structured_clarification_question(" Pick one ", options)

    assert isinstance(result, ClarificationQuestion)
    assert result.question == "Pick one"
    assert result.allow_other is True
    assert result.recommended == "Five"
    assert result.options == [
        QuestionOption(label="Five", recommended=True),
        QuestionOption(label="One"),
        QuestionOption(label="Two"),
        QuestionOption(label="Three"),
    ]
    assert result == build_structured_clarification_question(" Pick one ", options)


def test_explicit_recommendation_takes_priority():
    result = build_structured_clarification_question(
        "Pick one", ["Full", ("Minimal", True), "Balanced"], recommended="Balanced"
    )

    assert result.allow_other is True
    assert result.recommended == "Balanced"
    assert result.options == [
        QuestionOption(label="Balanced", recommended=True),
        QuestionOption(label="Minimal", recommended=True),
        QuestionOption(label="Full"),
    ]


@pytest.mark.parametrize("recommended", [None, "Unknown"])
def test_without_matching_recommendation_option_order_is_preserved(recommended):
    result = build_structured_clarification_question(
        "Pick one", ["Full", {"label": "Minimal"}, ("Balanced", False)], recommended
    )

    assert result.allow_other is True
    assert result.recommended is None
    assert result.options == [
        QuestionOption(label="Full"),
        QuestionOption(label="Minimal"),
        QuestionOption(label="Balanced"),
    ]
