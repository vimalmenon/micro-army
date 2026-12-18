from types import SimpleNamespace

import grooming


def _story_with_three_questions():
    return {
        "clarification_questions": [
            "First question?",
            {
                "text": "Second question?",
                "options": [
                    {"label": "A"},
                    {"label": "B"},
                    {"label": "C"},
                    {"label": "D"},
                    {"label": "Recommended", "recommended": True},
                ],
            },
            SimpleNamespace(
                text="Third question?",
                options=[("Yes", True), ("No", False)],
            ),
        ]
    }


def test_clarification_questions_returns_structured_questions_and_no_strings():
    questions = grooming.clarification_questions(_story_with_three_questions(), None)

    assert questions
    assert all(isinstance(question, dict) for question in questions)
    assert all(not isinstance(question, str) for question in questions)
    assert [question["text"] for question in questions] == [
        "First question?",
        "Second question?",
        "Third question?",
    ]
    for question in questions:
        assert set(question) == {"text", "options", "allow_other"}
        assert question["allow_other"] is True
        assert isinstance(question["options"], list)
        assert len(question["options"]) <= 4
        for option in question["options"]:
            assert isinstance(option, dict)
            assert set(option) == {"label", "recommended"}
            assert isinstance(option["label"], str)
            assert isinstance(option["recommended"], bool)
        if any(option["recommended"] for option in question["options"]):
            assert question["options"][0]["recommended"] is True


def test_second_question_options_capped_and_recommended_first():
    questions = grooming.clarification_questions(_story_with_three_questions(), None)

    assert questions[1]["options"] == [
        {"label": "Recommended", "recommended": True},
        {"label": "A", "recommended": False},
        {"label": "B", "recommended": False},
        {"label": "C", "recommended": False},
    ]


def test_third_question_tuple_options_preserve_recommended_first():
    questions = grooming.clarification_questions(_story_with_three_questions(), None)

    assert questions[2]["options"] == [
        {"label": "Yes", "recommended": True},
        {"label": "No", "recommended": False},
    ]


def test_question_order_preserved_including_analysis_after_explicit():
    story = {
        "clarification_questions": [
            "Story first?",
            {"text": "Story second?", "options": ["x"]},
        ],
        "open_questions": ["Story third?"],
    }
    analysis = {
        "needs_clarification": True,
        "clarification_questions": ["Analysis fourth?"],
    }

    questions = grooming.clarification_questions(story, analysis)

    assert [question["text"] for question in questions][:4] == [
        "Story first?",
        "Story second?",
        "Story third?",
        "Analysis fourth?",
    ]
    assert all(isinstance(question, dict) for question in questions)
    assert all(question["allow_other"] is True for question in questions)
    assert all(len(question["options"]) <= 4 for question in questions)


def test_empty_story_and_analysis_returns_empty_list_or_structured_fallback():
    assert grooming.clarification_questions({}, None) == []

    flagged = grooming.clarification_questions({"needs_clarification": True}, None)

    assert len(flagged) == 1
    assert isinstance(flagged[0], dict)
    assert not isinstance(flagged[0], str)
    assert flagged[0]["allow_other"] is True
    assert len(flagged[0]["options"]) <= 4


def test_builder_contract_caps_options_and_orders_recommended_first():
    result = grooming.build_clarification_question(
        "Choose",
        [
            "One",
            ("Two", False),
            {"label": "Three"},
            SimpleNamespace(label="Pick me", recommended=True),
            "Five",
        ],
    )

    assert result["text"] == "Choose"
    assert result["allow_other"] is True
    assert len(result["options"]) == 4
    assert result["options"][0] == {"label": "Pick me", "recommended": True}
    assert all(set(option) == {"label", "recommended"} for option in result["options"])
    assert [option["label"] for option in result["options"][1:]] == [
        "One",
        "Two",
        "Three",
    ]
