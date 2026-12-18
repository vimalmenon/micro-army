import inspect
from types import SimpleNamespace

import grooming


def test_builds_text_options_and_always_allows_other():
    result = grooming.build_clarification_question(
        " Which scope? ",
        [
            {"label": "Full", "recommended": False},
            {"label": "Minimal", "recommended": True},
        ],
    )

    assert result == {
        "text": "Which scope?",
        "options": [
            {"label": "Minimal", "recommended": True},
            {"label": "Full", "recommended": False},
        ],
        "allow_other": True,
    }


def test_caps_options_at_four_and_keeps_recommended_first():
    options = [
        {"label": "One"},
        {"label": "Two"},
        {"label": "Three"},
        {"label": "Four"},
        {"label": "Five", "recommended": True},
        {"label": "Six"},
        {"label": "Seven"},
    ]

    result = grooming.build_clarification_question("Pick one", options)

    assert result["allow_other"] is True
    assert len(result["options"]) == 4
    assert result["options"][0] == {"label": "Five", "recommended": True}
    assert [option["label"] for option in result["options"][1:]] == [
        "One",
        "Two",
        "Three",
    ]
    assert [option["recommended"] for option in result["options"][1:]] == [
        False,
        False,
        False,
    ]


def test_recommended_first_is_deterministic_and_supports_plain_or_models():
    options = [
        "Plain option",
        SimpleNamespace(label="Model option", recommended=False),
        SimpleNamespace(label="Recommended model", recommended=True),
    ]

    first = grooming.build_clarification_question("Choose", options)
    second = grooming.build_clarification_question("Choose", options)

    assert first == second
    assert first["options"][0] == {
        "label": "Recommended model",
        "recommended": True,
    }
    assert [option["label"] for option in first["options"][1:]] == [
        "Plain option",
        "Model option",
    ]
    assert all(set(option) == {"label", "recommended"} for option in first["options"])
    assert first["allow_other"] is True


def test_helper_has_type_annotations_and_docstring():
    helper = grooming.build_clarification_question
    signature = inspect.signature(helper)

    assert helper.__module__ == "grooming"
    assert helper.__doc__ and helper.__doc__.strip()
    assert all(
        parameter.annotation is not inspect.Parameter.empty
        for parameter in signature.parameters.values()
    )
    assert signature.return_annotation is not inspect.Signature.empty


def test_no_recommended_option_preserves_input_order():
    options = [
        {"label": "Full"},
        {"label": "Minimal", "recommended": False},
        {"label": "Balanced"},
    ]

    first = grooming.build_clarification_question("Choose", options)
    second = grooming.build_clarification_question("Choose", options)

    assert first == second
    assert [option["label"] for option in first["options"]] == [
        "Full",
        "Minimal",
        "Balanced",
    ]
    assert all(option["recommended"] is False for option in first["options"])
    assert first["allow_other"] is True


def test_build_clarification_question_preserves_text_and_enforces_cap_and_ordering():
    text = "Which lane should take this story?"
    result = grooming.build_clarification_question(
        text,
        [
            {"label": "API", "recommended": False},
            {"label": "UI", "recommended": True},
            {"label": "Docs"},
            {"label": "Infra"},
            {"label": "QA", "recommended": False},
        ],
    )

    assert result["text"] == text
    assert result["allow_other"] is True
    assert len(result["options"]) == 4
    assert result["options"][0] == {"label": "UI", "recommended": True}
    assert [option["label"] for option in result["options"][1:]] == [
        "API",
        "Docs",
        "Infra",
    ]
