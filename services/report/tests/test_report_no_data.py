import pytest

from models import (
    EXPLICIT_NO_DATA_LINE,
    NO_DATA_LINE,
    NO_DATA_LINE_TEXT,
    REPORT_NO_DATA_LINE,
    Report,
    display_bullets,
    render_report_bullets,
    resolve_report_bullets,
)


def test_no_data_line_constant_is_explicit_and_shared():
    assert NO_DATA_LINE == "no data"
    assert NO_DATA_LINE_TEXT == NO_DATA_LINE
    assert EXPLICIT_NO_DATA_LINE == NO_DATA_LINE
    assert REPORT_NO_DATA_LINE == NO_DATA_LINE


@pytest.mark.parametrize(
    ("bullets", "comment_text", "qa_verdict_text"),
    [
        (["groomed 2"], "", ""),
        ([], "", ""),
        (["groomed 2"], None, None),
        (["groomed 2"], "   ", "\n\t"),
    ],
)
def test_helper_returns_no_data_line_when_both_sources_empty(
    bullets, comment_text, qa_verdict_text
):
    assert resolve_report_bullets(bullets, comment_text, qa_verdict_text) == [
        NO_DATA_LINE
    ]


@pytest.mark.parametrize(
    ("bullets", "comment_text", "qa_verdict_text"),
    [
        (["groomed 2", "completed 1"], "Looked good", ""),
        (["groomed 2"], "", "QA passed"),
        (["groomed 2"], "  done ", "  "),
        (["groomed 2"], "comment", "verdict"),
    ],
)
def test_helper_returns_original_bullets_when_any_source_has_text(
    bullets, comment_text, qa_verdict_text
):
    assert resolve_report_bullets(bullets, comment_text, qa_verdict_text) == bullets


def test_helper_accepts_comment_and_qa_verdict_keywords_and_aliases():
    assert resolve_report_bullets(["b"], comment="has comment") == ["b"]
    assert resolve_report_bullets(["b"], qa_verdict="pass") == ["b"]
    assert resolve_report_bullets(["b"]) == [NO_DATA_LINE]
    assert display_bullets(["b"], comment="x") == ["b"]
    assert render_report_bullets(["b"], qa_verdict="fail") == ["b"]


def test_report_model_defaults_unchanged():
    report = Report()
    assert report.line == ""
    assert report.bullets == []
    assert report.no_data is False
