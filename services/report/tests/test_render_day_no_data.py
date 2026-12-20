"""Tests for the report day-rendering no-data branch."""

from __future__ import annotations

import duration_stats
from duration_stats import (
    NO_DATA_LINE,
    apply_no_data_line,
    render_day_bullets,
)


def test_day_with_no_source_text_emits_explicit_no_data_line_never_empty():
    assert NO_DATA_LINE
    assert apply_no_data_line([]) == [NO_DATA_LINE]
    assert apply_no_data_line([], comment_text="", qa_verdict_text="") == [NO_DATA_LINE]
    assert apply_no_data_line(
        ["stale bullet"], comment_text="  ", qa_verdict_text=None
    ) == [NO_DATA_LINE]
    assert render_day_bullets({}) == [NO_DATA_LINE]
    assert render_day_bullets({"bullets": []}) == [NO_DATA_LINE]
    assert render_day_bullets({"comments": [], "qa_verdicts": [], "bullets": []}) == [
        NO_DATA_LINE
    ]
    assert NO_DATA_LINE not in apply_no_data_line(["kept"], comment_text="x")


def test_day_with_only_comments_still_emits_bullets():
    assert apply_no_data_line([], comment_text="Shipped the fix") == ["Shipped the fix"]
    assert apply_no_data_line(
        ["Shipped the fix"], comment_text="Shipped the fix", qa_verdict_text=""
    ) == ["Shipped the fix"]
    assert render_day_bullets({"comment_text": "Only comment text"}) == [
        "Only comment text"
    ]
    assert render_day_bullets({"comments": ["one comment"]}) == ["one comment"]
    assert render_day_bullets({"comments": "comment"}, bullets=[]) == ["comment"]


def test_day_with_only_qa_verdicts_still_emits_bullets():
    assert apply_no_data_line([], qa_verdict_text="QA passed") == ["QA passed"]
    assert apply_no_data_line(
        ["QA passed"], comment_text="", qa_verdict_text="QA passed"
    ) == ["QA passed"]
    assert render_day_bullets({"qa_verdict": "pass"}) == ["pass"]
    assert render_day_bullets({"qa_verdicts": ["QA fail: lint"]}) == ["QA fail: lint"]
    assert render_day_bullets({"qa_verdict_text": "verdict"}, bullets=[]) == ["verdict"]


def test_supplied_bullets_are_returned_when_any_source_text_exists():
    bullets = ["What went well: shipped", "QA: pass"]
    assert (
        apply_no_data_line(bullets, comment_text="a comment", qa_verdict_text="")
        == bullets
    )
    assert (
        render_day_bullets({"comments": "c", "qa_verdicts": "q", "bullets": bullets})
        == bullets
    )
    assert (
        render_day_bullets(
            comments="only comment", qa_verdicts="only qa", bullets=bullets
        )
        == bullets
    )


def test_render_day_always_calls_apply_no_data_line(monkeypatch):
    calls = []
    real_helper = duration_stats.apply_no_data_line

    def spy(bullets=None, **kwargs):
        calls.append((bullets, kwargs))
        return real_helper(bullets, **kwargs)

    monkeypatch.setattr(duration_stats, "apply_no_data_line", spy)
    assert duration_stats.render_day(
        {"comments": "c", "qa_verdicts": "q", "bullets": ["b"]}
    ) == ["b"]
    assert duration_stats.render_day({}) == [NO_DATA_LINE]
    assert len(calls) == 2
    assert calls[0][0] == ["b"]
    assert calls[1][1]["comment_text"] is None
    assert calls[1][1]["qa_verdict_text"] is None


def test_render_day_supports_explicit_sources_and_never_returns_empty():
    assert render_day_bullets(comments="c", qa_verdicts="", bullets=[]) == ["c"]
    assert render_day_bullets(comments="", qa_verdicts="q", bullets=[]) == ["q"]
    assert render_day_bullets(comments="c", qa_verdicts="q", bullets=[]) == ["c", "q"]
    assert render_day_bullets(
        comments={"note": "nested"}, qa_verdicts={}, bullets=[]
    ) == ["nested"]
    assert render_day_bullets(comments=123, qa_verdicts=None, bullets=[]) == [
        NO_DATA_LINE
    ]


def test_apply_no_data_line_delegates_to_models_resolve_report_bullets(monkeypatch):
    calls = []
    real_resolve = duration_stats.resolve_report_bullets

    def spy(bullets=None, comment_text=None, qa_verdict_text=None, **kwargs):
        calls.append((bullets, comment_text, qa_verdict_text, kwargs))
        return real_resolve(bullets, comment_text, qa_verdict_text, **kwargs)

    monkeypatch.setattr(duration_stats, "resolve_report_bullets", spy)

    assert duration_stats.apply_no_data_line(
        [], comment_text="", qa_verdict_text=""
    ) == [duration_stats.NO_DATA_LINE]
    assert duration_stats.apply_no_data_line(
        ["b"], comment_text="c", qa_verdict_text=""
    ) == ["b"]
    assert duration_stats.apply_no_data_line(
        [], comment_text="c", qa_verdict_text=""
    ) == ["c"]
    assert len(calls) == 3
    assert calls[0][0] == [] and calls[0][1] is None and calls[0][2] is None
    assert calls[1][0] == ["b"] and calls[1][1] == "c" and calls[1][2] is None
    assert calls[2][0] == [] and calls[2][1] == "c" and calls[2][2] is None
