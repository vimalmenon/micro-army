import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import grooming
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
    assert grooming.clarification_questions(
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
    ) == ["What is the scope?", "Which screen?", "What are the acceptance criteria?"]


@pytest.mark.parametrize(
    "flag", ["needs_clarification", "clarification_needed", "ambiguous"]
)
def test_clarification_flag_without_questions(flag):
    questions = grooming.clarification_questions(story("A"), analysis(**{flag: True}))
    assert len(questions) == 1
    assert "acceptance criteria are ambiguous" in questions[0]


def test_missing_analysis_deduplicates_an_explicit_question():
    [missing] = grooming.clarification_questions({}, None)
    assert "Apollo analysis is unavailable" in missing
    assert grooming.clarification_questions(
        {"open_questions": ["What is the scope?", missing]}, None
    ) == ["What is the scope?", missing]


def test_uninspected_analysis_takes_precedence_over_sizing_validation():
    [question] = grooming.clarification_questions(
        {}, {"code_inspected": False, "effort": "unknown", "affected_files": 3}
    )
    assert "has not inspected the code" in question


def test_clarification_validates_sizing_fields():
    effort, files = grooming.clarification_questions(
        {}, {"effort": "XL", "affected_files": 3}
    )
    assert "valid effort size" in effort
    assert "affected_files list" in files
    assert grooming.clarification_questions({}, analysis("M", 4)) == []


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


@pytest.fixture
def upstream(monkeypatch):
    mocks = {
        name: AsyncMock()
        for name in ("get_backlog", "get_analysis", "update_state", "add_comment")
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(grooming, name, mock)
    return SimpleNamespace(**mocks)


def counts(result):
    return {key: value for key, value in result.items() if key != "results"}


def test_mixed_backlog(upstream):
    upstream.get_backlog.return_value = [
        story("A"),
        story("B"),
        story("C"),
        story("D", "Grooming"),
        story("E", "Grooming"),
        story("F", "Blocked", labels=["grooming"]),
        story("G", "Backlog"),
    ]
    upstream.get_analysis.side_effect = [
        analysis(),
        analysis("M"),
        analysis(files=4),
        analysis(files=3),
        analysis("L"),
    ]

    result = asyncio.run(grooming.run_grooming_pass())

    assert counts(result) == dict(
        total=7, flagged=2, groomed=1, unchanged=2, blocked=0, errors=0, skipped=2
    )
    assert upstream.get_analysis.await_args_list == [call(i) for i in "ABCDE"]
    assert upstream.update_state.await_args_list == [
        call("B", "Grooming"),
        call("C", "Grooming"),
        call("D", "Todo"),
    ]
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


def test_clarification_transitions_and_comments(upstream):
    upstream.get_backlog.return_value = [
        story("A"),
        story("B"),
        story("C"),
        story("D", "Blocked"),
        None,
    ]
    upstream.get_analysis.side_effect = [
        None,
        analysis(code_inspected=False),
        analysis(open_questions=["What is the scope?", "Which screen?"]),
    ]

    result = asyncio.run(grooming.run_grooming_pass())

    assert counts(result) == dict(
        total=5, flagged=0, groomed=0, unchanged=0, blocked=3, errors=0, skipped=2
    )
    assert upstream.get_analysis.await_args_list == [call(i) for i in "ABC"]
    assert upstream.update_state.await_args_list == [call(i, "Blocked") for i in "ABC"]
    assert [r["decision"] for r in result["results"]] == ["blocked"] * 3
    assert [r["new_state"] for r in result["results"]] == ["Blocked"] * 3
    assert result["results"][2]["questions"] == ["What is the scope?", "Which screen?"]
    assert upstream.add_comment.await_args_list == [
        call(r["identifier"], grooming.format_clarification_comment(r["questions"]))
        for r in result["results"]
    ]


def test_story_failures_do_not_stop_the_pass(upstream, caplog):
    upstream.get_backlog.return_value = [story(i) for i in "ABCD"]
    upstream.get_analysis.side_effect = [
        RuntimeError("analysis down"),
        analysis("M"),
        None,
        analysis("M"),
    ]
    upstream.update_state.side_effect = [UpstreamError("linear down"), None, None]
    upstream.add_comment.side_effect = UpstreamError("comments down")

    with caplog.at_level("ERROR", logger="grooming"):
        result = asyncio.run(grooming.run_grooming_pass())

    assert counts(result) == dict(
        total=4, flagged=1, groomed=0, unchanged=0, blocked=0, errors=3, skipped=0
    )
    assert upstream.update_state.await_args_list == [
        call("B", "Grooming"),
        call("C", "Blocked"),
        call("D", "Grooming"),
    ]
    upstream.add_comment.assert_awaited_once()
    assert upstream.add_comment.await_args.args[0] == "C"
    for r, error in zip(
        result["results"], ["analysis down", "linear down", "comments down"]
    ):
        assert r["decision"] == "error"
        assert r["new_state"] == r["previous_state"] == "Todo"
        assert r["error"] == error
        assert f"story {r['identifier']} failed: {error}" in caplog.text
    assert result["results"][-1]["decision"] == "flagged"


def test_backlog_failure_propagates(upstream):
    upstream.get_backlog.side_effect = UpstreamError("backlog down")
    with pytest.raises(UpstreamError, match="backlog down"):
        asyncio.run(grooming.run_grooming_pass())
    upstream.get_analysis.assert_not_awaited()


def test_grooming_does_not_import_po_or_snapshot():
    source = Path(grooming.__file__).read_text()
    assert "from po" not in source
    assert "import po" not in source
    assert "suggest_snapshot" not in source
