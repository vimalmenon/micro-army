import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import grooming
import issue_client
import pytest
from athena_client import UpstreamError


def analysis(effort="S", files=0, **extra):
    return {"effort": effort, "affected_files": ["file"] * files, **extra}


def story(identifier, state="Todo", **extra):
    return {
        "identifier": identifier,
        "state": state,
        "title": f"Story {identifier}",
        **extra,
    }


def assert_question_contract(questions):
    for question in questions:
        assert isinstance(question, dict)
        assert set(question) >= {"text", "options", "allow_other"}
        assert isinstance(question["text"], str) and question["text"].strip()
        assert question["allow_other"] is True
        options = question["options"]
        assert isinstance(options, list)
        assert len(options) <= 4
        recommended = [option["recommended"] for option in options]
        assert all(isinstance(value, bool) for value in recommended)
        assert recommended == sorted(recommended, reverse=True)


@pytest.mark.parametrize(
    ("value", "small", "count"),
    [
        (analysis(), True, 0),
        (analysis(files=1), True, 1),
        (analysis(files=3), True, 3),
        (analysis(files=4), False, 4),
        (analysis("M"), False, 0),
        (analysis("L"), False, 0),
        (analysis(" s "), True, 0),
        ({"affected_files": ["file"]}, False, 1),
        (None, False, 0),
        ([], False, 0),
        (analysis(code_inspected=False), False, 0),
        ({"effort": "S"}, True, 0),
        ({"effort": "S", "affected_files": None}, True, 0),
        ({"effort": "S", "affected_files": "not-a-list"}, False, 0),
    ],
)
def test_smallness(value, small, count):
    assert grooming.is_small(value) is small
    assert grooming.affected_file_count(value) == count


def test_clarification_merges_explicit_questions_in_order():
    questions = grooming.clarification_questions(
        story(
            "A",
            needs_clarification=True,
            clarification_questions=[" What is the scope? ", "", None],
            open_questions="Which screen?",
        ),
        analysis(
            clarification_needed=True,
            clarification_questions="Which screen?",
            open_questions=["What are the acceptance criteria?"],
        ),
    )
    assert_question_contract(questions)
    assert [q["text"] for q in questions] == [
        "What is the scope?",
        "Which screen?",
        "What are the acceptance criteria?",
    ]


def test_clarification_normalizes_mixed_questions():
    questions = grooming.clarification_questions(
        story(
            "A",
            clarification_questions=[
                {
                    "text": " Which scope? ",
                    "options": [
                        {"label": "Full refactor", "recommended": False},
                        {"label": "Minimal fix", "recommended": True},
                    ],
                    "allow_other": False,
                },
                "Which screen?",
                SimpleNamespace(
                    text="Which rollout?",
                    options=(SimpleNamespace(label="Gradual", recommended=True),),
                ),
                {"text": " "},
                SimpleNamespace(text=123),
                {"text": "When?", "options": "not a list"},
            ],
        ),
        analysis(open_questions=["Which scope?"], code_inspected=False),
    )
    assert_question_contract(questions)
    assert [q["text"] for q in questions[:-1]] == [
        "Which scope?",
        "Which screen?",
        "Which rollout?",
        "When?",
    ]
    assert "has not inspected the code" in questions[-1]["text"]
    assert [q["options"] for q in questions] == [
        [
            {"label": "Minimal fix", "recommended": True},
            {"label": "Full refactor", "recommended": False},
        ],
        [],
        [{"label": "Gradual", "recommended": True}],
        [],
        [],
    ]


def test_clarification_caps_explicit_options_after_prioritizing_recommendations():
    options = [{"label": label} for label in ("One", "Two", "Three", "Four")] + [
        {"label": "Five", "recommended": True},
        {"label": "Six", "recommended": True},
    ]
    questions = grooming.clarification_questions(
        story("A", open_questions=[{"text": "Which option?", "options": options}]), None
    )
    assert_question_contract(questions)
    [question] = questions
    assert len(question["options"]) == 4
    assert question["options"][0]["recommended"] is True
    assert [option["label"] for option in question["options"]] == [
        "Five",
        "Six",
        "One",
        "Two",
    ]


@pytest.mark.parametrize(
    "flag", ["needs_clarification", "clarification_needed", "ambiguous"]
)
def test_clarification_flag_without_questions(flag):
    questions = grooming.clarification_questions(story("A"), analysis(**{flag: True}))
    assert_question_contract(questions)
    assert len(questions) == 1
    assert "acceptance criteria are ambiguous" in questions[0]["text"]


def test_missing_analysis_only_reports_explicit_questions_in_order():
    assert grooming.clarification_questions({}, None) == []
    questions = grooming.clarification_questions(
        {
            "clarification_questions": ["What is the scope?", "Which screen?"],
            "open_questions": [" Which screen? ", "What are the criteria?"],
        },
        None,
    )
    assert_question_contract(questions)
    assert [q["text"] for q in questions] == [
        "What is the scope?",
        "Which screen?",
        "What are the criteria?",
    ]


def test_uninspected_analysis_takes_precedence_over_sizing_validation():
    questions = grooming.clarification_questions(
        {}, {"code_inspected": False, "effort": "unknown", "affected_files": 3}
    )
    assert_question_contract(questions)
    [question] = questions
    assert "has not inspected the code" in question["text"]


def test_clarification_validates_sizing_fields():
    questions = grooming.clarification_questions(
        {}, {"effort": "XL", "affected_files": 3}
    )
    assert_question_contract(questions)
    effort, files = questions
    assert "valid effort size" in effort["text"]
    assert "affected_files list" in files["text"]
    assert grooming.clarification_questions({}, analysis("M", 4)) == []


def test_clarification_flags_empty_affected_files():
    questions = grooming.clarification_questions({}, analysis(code_inspected=True))
    assert_question_contract(questions)
    [question] = questions
    assert "no affected files" in question["text"]


def test_clarification_flags_glob_only_affected_files():
    questions = grooming.clarification_questions(
        {},
        {
            "effort": "S",
            "code_inspected": True,
            "affected_files": ["web/apps/admin/src/**/*.tsx", "components/**/*.tsx"],
        },
    )
    assert_question_contract(questions)
    [question] = questions
    assert "glob" in question["text"]


def test_clarification_comment():
    body = grooming.format_clarification_comment(
        ["What is the scope?", "Which screen?"]
    )
    assert "Open questions:\n- What is the scope?\n- Which screen?" in body
    assert "Moved to Blocked" in body
    assert "back to Todo" in body


@pytest.mark.parametrize(
    ("state", "value", "decision", "new_state", "reason"),
    [
        (" todo ", analysis(), "unchanged", "Todo", "small"),
        ("Todo", analysis("M"), "flagged", "Grooming", "effort=M"),
        ("Todo", analysis(files=4), "flagged", "Grooming", "affected_files=4"),
        ("Grooming", analysis(), "groomed", "Todo", "returned to Todo"),
        ("Grooming", analysis("L"), "unchanged", "Grooming", "not small yet"),
        ("Grooming", None, "unchanged", "Grooming", "analysis unavailable"),
        ("Todo", [], "unchanged", "Todo", "analysis unavailable"),
        ("Todo", analysis(ambiguous=True), "blocked", "Blocked", "needs clarification"),
        (
            "Grooming",
            analysis(ambiguous=True),
            "blocked",
            "Blocked",
            "needs clarification",
        ),
    ],
)
def test_classify_story(state, value, decision, new_state, reason):
    result = grooming.classify_story(story("A", state), value)
    assert result["identifier"] == "A"
    assert result["title"] == "Story A"
    assert result["previous_state"] == state.strip().title()
    assert result["decision"] == decision
    assert result["new_state"] == new_state
    assert reason in result["reason"]
    assert_question_contract(result["questions"])
    if decision == "blocked":
        assert result["small"] is True
        assert result["questions"]


@pytest.mark.parametrize(
    "state", ["Blocked", "Backlog", "Ready", "In Progress", "Done", ""]
)
def test_classify_story_skips_out_of_scope_states(state):
    result = grooming.classify_story(story("A", state, ambiguous=True), None)
    assert result["decision"] == "skipped"
    assert result["previous_state"] == result["new_state"] == state
    assert f"'{state or 'unknown'}' is outside grooming scope" in result["reason"]


@pytest.mark.parametrize(
    ("fields", "expected_codes"),
    [
        ({}, {"unparented_story", "missing_acceptance_criteria"}),
        ({"parent": "P"}, set()),
        ({"children": ["C"], "description": "## 2. Acceptance Criteria\nWorks"}, set()),
        ({"sub_stories": ["C"], "specs": {"acceptance_criteria": ["Works"]}}, set()),
    ],
)
def test_classify_story_reports_structure_without_changing_decision(
    fields, expected_codes
):
    result = grooming.classify_story(story("A", **fields), analysis())
    assert result["decision"] == "unchanged"
    assert result["new_state"] == "Todo"
    assert result["structure_compliant"] is (not expected_codes)
    violations = result["structure_violations"]
    assert {violation["code"] for violation in violations} == expected_codes
    assert all(violation["blocking"] for violation in violations)


def test_in_review_is_structurally_valid_even_when_skipped_by_grooming():
    result = grooming.classify_story(story("A", "In Review", parent="P"), None)
    assert result["decision"] == "skipped"
    assert result["structure_compliant"] is True
    assert result["structure_violations"] == []


@pytest.fixture
def upstream(monkeypatch):
    mocks = {
        name: AsyncMock()
        for name in ("get_backlog", "get_analysis", "update_state", "add_comment")
    }
    mocks["list_analyses"] = AsyncMock(return_value=[])
    for name, mock in mocks.items():
        monkeypatch.setattr(grooming, name, mock)
    mocks["query_items"] = AsyncMock(return_value=[])
    monkeypatch.setattr(grooming, "query_items", mocks["query_items"])
    persist = AsyncMock(return_value=None)
    monkeypatch.setattr(grooming, "persist_grooming_status", persist)
    mocks["persist_grooming_status"] = persist
    return SimpleNamespace(**mocks)


@pytest.fixture
def split_pass(monkeypatch):
    mock = AsyncMock(return_value={})
    monkeypatch.setattr(grooming, "run_split_pass", mock)
    return mock


@pytest.fixture
def real_split(monkeypatch):
    mocks = {name: AsyncMock() for name in ("plan_split", "create_issue", "add_label")}
    for name in ("plan_split", "create_issue"):
        monkeypatch.setattr(grooming, name, mocks[name])
    monkeypatch.setattr(issue_client, "add_label", mocks["add_label"])
    return SimpleNamespace(**mocks)


def counts(result):
    return {
        key: value for key, value in result.items() if key not in {"results", "split"}
    }


def test_mixed_backlog(upstream, split_pass):
    upstream.get_backlog.return_value = [
        story("A"),
        story("B"),
        story("C"),
        story("D", "Grooming"),
        story("E", "Grooming"),
        story("F", "Blocked", labels=["grooming"]),
        story("G", "Backlog"),
    ]
    upstream.list_analyses.return_value = [
        analysis(identifier="A"),
        analysis("M", identifier="B"),
        analysis(files=4, identifier="C"),
        analysis(files=3, identifier="D"),
        analysis("L", identifier="E"),
    ]
    summary = {"total": 3, "split": 1, "results": [{"created": ["B-1"]}]}

    async def split_after_transitions(backlog, *, limit=None):
        assert upstream.update_state.await_args_list == [
            call("B", "Grooming"),
            call("C", "Grooming"),
            call("D", "Todo"),
        ]
        upstream.list_analyses.assert_awaited_once()
        return summary

    split_pass.side_effect = split_after_transitions

    result = asyncio.run(grooming.run_grooming_pass())

    split_pass.assert_awaited_once_with(
        upstream.get_backlog.return_value, limit=grooming.MAX_SPLITS_PER_PASS
    )
    upstream.persist_grooming_status.assert_awaited_once_with(
        promoted=0, flagged=2, split=1
    )
    assert result["split"] == {**summary, "error": None}
    assert counts(result) == dict(
        total=7,
        flagged=2,
        groomed=1,
        promoted=0,
        unchanged=2,
        blocked=0,
        errors=0,
        skipped=2,
    )
    upstream.add_comment.assert_not_awaited()
    assert [(r["identifier"], r["decision"]) for r in result["results"]] == [
        ("A", "unchanged"),
        ("B", "flagged"),
        ("C", "flagged"),
        ("D", "groomed"),
        ("E", "unchanged"),
    ]
    assert "effort=M" in result["results"][1]["reason"]
    assert "affected_files=4" in result["results"][2]["reason"]


def test_child_description_adds_default_test_plan():
    child = {"description": "Do x.", "acceptance_criteria": ["Y"]}
    assert "\n\n## Test Plan\n- " in grooming.child_description(child)

    child["description"] += "\n\n## Test Plan\nRun the x test."
    description = grooming.child_description(child)
    assert description.count("## Test Plan") == 1
    assert "## Test Plan\nRun the x test." in description


@pytest.mark.usefixtures("split_pass")
def test_grooming_pass_promotes_small_ready_todo_story(upstream):
    child = story(
        "ID",
        description="## Acceptance criteria\n- Y\n\n## Test Plan\n- Verify Y",
        priority=2,
        parent="P",
    )
    upstream.get_backlog.return_value = [child]
    upstream.list_analyses.return_value = [analysis(identifier="ID", files=1)]

    result = asyncio.run(grooming.run_grooming_pass())

    [outcome] = result["results"]
    assert outcome["decision"] == "promoted"
    assert outcome["new_state"] == child["state"] == "Ready"
    assert result["promoted"] == 1
    upstream.update_state.assert_awaited_once_with("ID", "Ready")


@pytest.mark.usefixtures("split_pass")
def test_grooming_pass_leaves_small_todo_without_test_plan_in_todo(upstream):
    upstream.get_backlog.return_value = [
        story("ID", description="## Acceptance criteria\n- Y", priority=2, parent="P")
    ]
    upstream.list_analyses.return_value = [analysis(identifier="ID", files=1)]

    result = asyncio.run(grooming.run_grooming_pass())

    [outcome] = result["results"]
    assert outcome["decision"] == "unchanged"
    assert outcome["new_state"] == "Todo"
    assert result["promoted"] == 0
    upstream.update_state.assert_not_awaited()


@pytest.mark.usefixtures("split_pass")
@pytest.mark.parametrize("saved_criteria", [False, True])
def test_grooming_pass_validates_main_story_with_children_from_backlog(
    upstream, saved_criteria
):
    upstream.get_backlog.return_value = [
        story("P", description="## Test Plan\nRun the test"),
        story("C", state=None, title=None, parent="P"),
    ]
    upstream.list_analyses.return_value = [analysis(identifier="P")]
    if saved_criteria:
        upstream.query_items.return_value = [
            {"id": "specs:P", "acceptance_criteria": "Check output"}
        ]

    result = asyncio.run(grooming.run_grooming_pass())

    assert result["unchanged"] == result["skipped"] == 1
    assert result["blocked"] == result["errors"] == 0
    main, child = result["results"]
    assert main["identifier"] == "P"
    assert main["structure_compliant"] is saved_criteria
    assert [v["code"] for v in main["structure_violations"]] == (
        [] if saved_criteria else ["missing_acceptance_criteria"]
    )
    assert [v["code"] for v in child["structure_violations"]] == ["invalid_state"]
    upstream.query_items.assert_awaited_once()
    upstream.update_state.assert_not_awaited()


@pytest.mark.usefixtures("split_pass")
def test_fresh_split_child_stays_todo_without_analysis(upstream):
    child = story(
        "C",
        parent="P",
        description=grooming.child_description(
            {
                "description": "Render the settings screen.",
                "acceptance_criteria": ["Settings open from the menu."],
            }
        ),
    )
    classified = grooming.classify_story(child, None)
    assert classified["decision"] == "unchanged"
    assert classified["new_state"] == "Todo"
    assert classified["questions"] == []
    assert classified["small"] is False
    upstream.get_backlog.return_value = [child]

    result = asyncio.run(grooming.run_grooming_pass())

    assert result["unchanged"] == 1
    assert result["blocked"] == result["errors"] == 0
    assert result["results"][0]["new_state"] == "Todo"
    upstream.update_state.assert_not_awaited()
    upstream.add_comment.assert_not_awaited()


@pytest.mark.usefixtures("split_pass")
def test_clarification_transitions_and_comments(upstream):
    upstream.get_backlog.return_value = [
        story("A", needs_clarification=True),
        story("B"),
        story("C", open_questions=["What is the scope?", "Which screen?"]),
        story("D", "Blocked"),
        None,
    ]
    upstream.list_analyses.return_value = [
        analysis(identifier="B", code_inspected=False),
    ]

    result = asyncio.run(grooming.run_grooming_pass())

    assert counts(result) == dict(
        total=5,
        flagged=0,
        groomed=0,
        promoted=0,
        unchanged=0,
        blocked=3,
        errors=0,
        skipped=2,
    )
    upstream.list_analyses.assert_awaited_once()
    assert upstream.update_state.await_args_list == [call(i, "Blocked") for i in "ABC"]
    assert [r["decision"] for r in result["results"]] == ["blocked"] * 3
    assert [r["new_state"] for r in result["results"]] == ["Blocked"] * 3
    flagged, uninspected, explicit = result["results"]
    for row in result["results"]:
        assert_question_contract(row["questions"])
    assert "are ambiguous" in flagged["questions"][0]["text"]
    assert "has not inspected the code" in uninspected["questions"][0]["text"]
    assert [q["text"] for q in explicit["questions"]] == [
        "What is the scope?",
        "Which screen?",
    ]
    assert (
        explicit["reason"] == "needs clarification: What is the scope?; Which screen?"
    )
    assert upstream.add_comment.await_args_list == [
        call(r["identifier"], grooming.format_clarification_comment(r["questions"]))
        for r in result["results"]
    ]


@pytest.mark.usefixtures("split_pass")
def test_story_failures_do_not_stop_the_pass(upstream, caplog):
    upstream.get_backlog.return_value = [
        story("A"),
        story("B"),
        story("C", open_questions="What is the scope?"),
        story("D"),
    ]
    upstream.list_analyses.return_value = [
        analysis("M", identifier="B", code_inspected=True, files=1),
        analysis("M", identifier="D", code_inspected=True, files=1),
    ]
    upstream.update_state.side_effect = [UpstreamError("linear down"), None, None]
    upstream.add_comment.side_effect = UpstreamError("comments down")

    with caplog.at_level("ERROR", logger="grooming"):
        result = asyncio.run(grooming.run_grooming_pass())

    assert counts(result) == dict(
        total=4,
        flagged=1,
        groomed=0,
        promoted=0,
        unchanged=1,
        blocked=0,
        errors=2,
        skipped=0,
    )
    assert upstream.update_state.await_args_list == [
        call("B", "Grooming"),
        call("C", "Blocked"),
        call("D", "Grooming"),
    ]
    upstream.add_comment.assert_awaited_once()
    assert upstream.add_comment.await_args.args[0] == "C"
    first, *failures, last = result["results"]
    assert (first["identifier"], first["decision"]) == ("A", "unchanged")
    assert len(caplog.records) == 2
    for r, error in zip(failures, ["linear down", "comments down"]):
        assert r["decision"] == "error"
        assert r["previous_state"] == "Todo"
        assert r["new_state"] == ("Blocked" if error == "comments down" else "Todo")
        assert r["structure_compliant"] is False
        assert r["structure_violations"]
        assert r["error"] == error
        assert f"story {r['identifier']} failed: {error}" in caplog.text
    assert (last["identifier"], last["decision"]) == ("D", "flagged")


def test_backlog_failure_propagates(upstream):
    upstream.get_backlog.side_effect = UpstreamError("backlog down")
    with pytest.raises(UpstreamError, match="backlog down"):
        asyncio.run(grooming.run_grooming_pass())
    upstream.list_analyses.assert_not_awaited()


def test_split_failure_preserves_classification_report(upstream, split_pass, caplog):
    upstream.get_backlog.return_value = [story("P")]
    upstream.list_analyses.return_value = [
        analysis("M", identifier="P", code_inspected=True, files=1)
    ]
    split_pass.side_effect = UpstreamError("split backlog down")

    result = asyncio.run(grooming.run_grooming_pass())

    assert result["flagged"] == 1
    assert result["errors"] == 0
    assert result["results"][0]["decision"] == "flagged"
    assert result["split"] == {
        "total": 0,
        "split": 0,
        "results": [],
        "error": "split backlog down",
    }
    assert "grooming: split pass failed: split backlog down" in caplog.text


def test_split_children_have_analysis_in_next_cycle(
    upstream, real_split, split_store, monkeypatch
):
    backlog = {"P": story("P", priority=2, labels=["profile:admin"])}
    analyses = {"P": analysis("M")}
    upstream.get_backlog.side_effect = lambda: [
        item.copy() for item in backlog.values()
    ]
    upstream.get_analysis.side_effect = analyses.get
    upstream.list_analyses.side_effect = lambda: [
        {"identifier": identifier, **value} for identifier, value in analyses.items()
    ]
    upstream.update_state.side_effect = lambda identifier, state: backlog[
        identifier
    ].update(state=state)

    async def analyze(identifier, *, require_storage):
        assert require_storage
        assert backlog[identifier]["state"] == "Backlog"
        analyses[identifier] = analysis(code_inspected=True, files=1)
        return analyses[identifier]

    monkeypatch.setattr(grooming, "analyze_story", analyze)

    real_split.plan_split.return_value = [
        {
            "title": "Small change",
            "description": "First scope",
            "effort": "S",
            "affected_files": ["file"],
            "acceptance_criteria": ["The focused test passes."],
        }
    ]

    async def create(title, description, priority, parent, labels=None):
        backlog["P-1"] = story(
            "P-1",
            "Backlog",
            title=title,
            description=description,
            priority=priority,
            parent=parent,
            labels=list(labels or []),
        )
        return {"identifier": "P-1"}

    real_split.create_issue.side_effect = create

    result = asyncio.run(grooming.run_grooming_pass())

    assert result["flagged"] == 1
    assert result["results"][0]["new_state"] == "Grooming"
    real_split.create_issue.assert_awaited_once_with(
        "Small change",
        "First scope\n\n## Acceptance criteria\n- The focused test passes.\n\n"
        f"{grooming.DEFAULT_TEST_PLAN}",
        2,
        "P",
        ["profile:admin"],
    )
    assert upstream.update_state.await_args_list == [
        call("P", "Grooming"),
        call("P-1", "Todo"),
    ]
    real_split.add_label.assert_not_awaited()
    assert result["split"] == {
        "total": 1,
        "split": 1,
        "results": [
            {
                "identifier": "P",
                "created": ["P-1"],
                "rejected": [],
                "archived": False,
                "main_story": True,
                "skipped": False,
            }
        ],
        "error": None,
    }
    second = asyncio.run(grooming.run_grooming_pass())
    generated = next(r for r in second["results"] if r["identifier"] == "P-1")
    assert generated["decision"] == "promoted"
    assert generated["new_state"] == "Ready"
    assert second["split"]["split"] == 0
    real_split.create_issue.assert_awaited_once()


def test_split_pass_is_bounded(monkeypatch):
    backlog = [story(identifier, "Grooming") for identifier in "ABC"]
    split = AsyncMock(side_effect=lambda item: {"identifier": item["identifier"]})
    monkeypatch.setattr(grooming, "_split_with_claim", split)

    result = asyncio.run(grooming.run_split_pass(backlog=backlog, limit=2))

    assert split.await_args_list == [call(backlog[0]), call(backlog[1])]
    assert result["total"] == 2


def test_split_pass_unbounded_by_default(monkeypatch):
    backlog = [story(identifier, "Grooming") for identifier in "ABC"]
    split = AsyncMock(side_effect=lambda item: {"identifier": item["identifier"]})
    monkeypatch.setattr(grooming, "_split_with_claim", split)

    result = asyncio.run(grooming.run_split_pass(backlog=backlog))

    assert split.await_args_list == [call(item) for item in backlog]
    assert result["total"] == 3


def test_split_pass_skips_do_not_consume_budget(monkeypatch):
    backlog = [story("P", "Grooming"), story("X", "Grooming"), story("Y", "Grooming")]
    split = AsyncMock(
        side_effect=[
            {"identifier": "P", "skipped": True, "reason": "already has children"},
            {"identifier": "X", "created": ["X-1"]},
        ]
    )
    monkeypatch.setattr(grooming, "_split_with_claim", split)

    result = asyncio.run(grooming.run_split_pass(backlog=backlog, limit=1))

    assert split.await_args_list == [call(backlog[0]), call(backlog[1])]
    assert result["total"] == 2
    assert result["split"] == 1


def test_grooming_does_not_import_po_or_snapshot():
    source = Path(grooming.__file__).read_text()
    assert "from po" not in source
    assert "import po" not in source
    assert "suggest_snapshot" not in source


def test_clarification_comment_renders_structured_questions_numbered_with_recommended():
    body = grooming.format_clarification_comment(
        [
            {
                "text": "Which scope should this cover?",
                "options": [
                    {"label": "Minimal fix", "recommended": True},
                    {"label": "Full refactor", "recommended": False},
                ],
                "allow_other": True,
            },
            {
                "text": "Which screen is affected?",
                "options": [
                    {"label": "Dashboard", "recommended": False},
                    {"label": "Backlog", "recommended": True},
                ],
            },
            {"text": "Should the legacy path stay?"},
        ]
    )

    assert "1. Which scope should this cover?" in body
    assert "   1. Minimal fix (Recommended)" in body
    assert "   2. Full refactor\n" in body
    assert "2. Which screen is affected?" in body
    assert "   1. Dashboard\n" in body
    assert "   2. Backlog (Recommended)" in body
    assert "3. Should the legacy path stay?" in body
    assert body.count("(Recommended)") == 2
    assert (
        "Grooming clarification needed before this story can be sized or split:" in body
    )
    assert (
        "Moved to Blocked by the grooming pass. Please answer the open questions "
        "and move the story back to Todo to resume grooming." in body
    )


def test_clarification_comment_renders_model_style_structured_questions():
    class Option:
        def __init__(self, label, recommended=False):
            self.label = label
            self.recommended = recommended

    class Question:
        def __init__(self, text, options=()):
            self.text = text
            self.options = list(options)

    body = grooming.format_clarification_comment(
        [Question("Which scope?", [Option("Minimal", True), Option("Full")])]
    )

    assert "1. Which scope?" in body
    assert "   1. Minimal (Recommended)" in body
    assert "   2. Full\n" in body


def test_clarification_comment_keeps_legacy_bullets_for_plain_strings():
    body = grooming.format_clarification_comment(["What is the scope?"])

    assert "(Recommended)" not in body
    assert body == (
        "Grooming clarification needed before this story can be sized or split:\n\n"
        "Open questions:\n- What is the scope?\n\n"
        "Moved to Blocked by the grooming pass. Please answer the open questions "
        "and move the story back to Todo to resume grooming."
    )


def test_clarification_comment_skips_malformed_questions():
    body = grooming.format_clarification_comment(
        [
            "",
            None,
            {"text": "  "},
            {
                "text": "Valid?",
                "options": [{"label": ""}, {"label": "Yes", "recommended": True}],
            },
        ]
    )

    assert "1. Valid?" in body
    assert "   1. Yes (Recommended)" in body
    assert body.count("\n1. ") == 1


def test_clarification_comment_renders_real_blocked_question_models():
    from models import BlockedQuestion, QuestionOption

    body = grooming.format_clarification_comment(
        [
            BlockedQuestion(
                id="q1",
                text="Which scope should this cover?",
                options=[
                    QuestionOption(label="Minimal fix", recommended=True),
                    QuestionOption(label="Full refactor"),
                ],
                allow_other=True,
                asked_at="2026-12-18T00:00:00Z",
                asked_by="grooming",
            )
        ]
    )

    assert "1. Which scope should this cover?" in body
    assert "   1. Minimal fix (Recommended)" in body
    assert "   2. Full refactor\n" in body


def test_clarification_questions_return_structured_objects_preserving_content_and_order():
    questions = grooming.clarification_questions(
        story(
            "A",
            clarification_questions=[
                "First question?",
                {
                    "text": "Second question?",
                    "options": [
                        {"label": "One"},
                        {"label": "Two"},
                        {"label": "Three"},
                        {"label": "Four"},
                        {"label": "Pick me", "recommended": True},
                        {"label": "Also", "recommended": True},
                    ],
                },
                SimpleNamespace(
                    text="Third question?",
                    options=(("Yes", True), ("No", False)),
                ),
            ],
        ),
        analysis(open_questions=["Fourth question?"], code_inspected=False),
    )

    assert isinstance(questions, list)
    assert all(isinstance(question, dict) for question in questions)
    assert not any(isinstance(question, str) for question in questions)

    assert [question["text"] for question in questions] == [
        "First question?",
        "Second question?",
        "Third question?",
        "Fourth question?",
        "Apollo has not inspected the code; confirm affected files and scope before grooming or splitting.",
    ]
    assert all(question["allow_other"] is True for question in questions)
    for question in questions:
        assert isinstance(question["options"], list)
        assert len(question["options"]) <= 4
        if any(option["recommended"] for option in question["options"]):
            assert question["options"][0]["recommended"] is True

    assert questions[1]["options"] == [
        {"label": "Pick me", "recommended": True},
        {"label": "Also", "recommended": True},
        {"label": "One", "recommended": False},
        {"label": "Two", "recommended": False},
    ]
    assert questions[2]["options"] == [
        {"label": "Yes", "recommended": True},
        {"label": "No", "recommended": False},
    ]


@pytest.mark.parametrize(
    ("case_story", "case_analysis"),
    [
        ({"needs_clarification": True}, None),
        ({"clarification_questions": ["Which?"]}, None),
        ({}, {"code_inspected": False}),
        ({}, analysis(effort="XL", files=2)),
        (
            {
                "clarification_questions": [
                    {
                        "text": "Pick?",
                        "options": ["A", "B", "C", "D", "E", ("R", True)],
                    }
                ]
            },
            None,
        ),
    ],
)
def test_clarification_questions_allow_other_and_bounded_options_for_every_item(
    case_story, case_analysis
):
    questions = grooming.clarification_questions(case_story, case_analysis)

    assert questions
    assert not any(isinstance(question, str) for question in questions)
    for question in questions:
        assert isinstance(question, dict)
        assert question["allow_other"] is True
        options = question["options"]
        assert isinstance(options, list)
        assert len(options) <= 4
        if any(option["recommended"] for option in options):
            assert options[0]["recommended"] is True


def test_grooming_pass_names_the_input_that_failed(monkeypatch):
    """A stalled Mnemosyne read must surface a message, not an empty 502."""

    async def boom():
        raise RuntimeError("")

    monkeypatch.setattr(grooming, "get_backlog", boom)
    with pytest.raises(UpstreamError) as excinfo:
        asyncio.run(grooming._load_pass_inputs())
    message = str(excinfo.value)
    assert "backlog fetch failed" in message
    assert "RuntimeError" in message
