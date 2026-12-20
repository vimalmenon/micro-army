"""Focused no-data branch coverage for report day bullets."""

import pytest

from models import NO_DATA_LINE, Report, resolve_report_bullets


def test_no_comments_and_no_qa_verdicts_emits_explicit_no_data_line():
    bullets = resolve_report_bullets(["groomed 1"], "", "")

    assert bullets == [NO_DATA_LINE]
    assert bullets == ["no data"]
    assert bullets


@pytest.mark.parametrize(
    ("comment_text", "qa_verdict_text", "source_bullets"),
    [
        ("Only a comment is present", "", ["comment: Only a comment is present"]),
        ("", "Only a QA verdict is present", ["qa: Only a QA verdict is present"]),
    ],
)
def test_only_comments_or_only_qa_verdicts_still_emit_bullets(
    comment_text, qa_verdict_text, source_bullets
):
    bullets = resolve_report_bullets(source_bullets, comment_text, qa_verdict_text)

    assert bullets == source_bullets
    assert bullets != [NO_DATA_LINE]


@pytest.mark.parametrize(
    ("comment_text", "qa_verdict_text", "source_bullets"),
    [
        ("", "", []),
        ("", "", ["groomed 1", "completed 1"]),
        ("comment only", "", ["comment bullet"]),
        ("", "qa verdict only", ["qa bullet"]),
        ("comment", "qa verdict", ["comment bullet", "qa bullet"]),
    ],
)
def test_resolved_bullet_list_is_never_empty(
    comment_text, qa_verdict_text, source_bullets
):
    bullets = resolve_report_bullets(source_bullets, comment_text, qa_verdict_text)

    assert isinstance(bullets, list)
    assert len(bullets) >= 1


def test_no_data_branch_does_not_mutate_report_defaults():
    report = Report(bullets=resolve_report_bullets([], None, None))
    assert report.bullets == [NO_DATA_LINE]
