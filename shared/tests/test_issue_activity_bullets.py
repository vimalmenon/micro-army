import pytest

from shared.issue_activity import (
    extract_retro_bullets,
    extract_verbatim_bullets,
    extract_went_well_and_wrong_bullets,
)


def test_preserves_exact_spacing_after_marker():
    body = "## What went well\n\t -  leading  double  spaces  \n-"
    assert extract_verbatim_bullets(body)["went_well"] == [
        " leading  double  spaces  ",
        "",
    ]


def test_preserves_multiline_bullet_until_blank_or_unindented_line():
    body = (
        "## What went well\n"
        "- COM-1: first line  \n    indented second\n\tthird\n"
        "not a continuation\n    ignored\n"
        "- second bullet\n\n    also ignored"
    )
    assert extract_verbatim_bullets(body)["went_well"] == [
        "COM-1: first line  \n    indented second\n\tthird",
        "second bullet",
    ]


def test_preserves_unicode():
    text = "COM-2: caf\u00e9 \u2014 \u65e5\u672c\u8a9e \u2728 \U0001f680"
    assert extract_verbatim_bullets(f"## What went wrong\n- {text}")["went_wrong"] == [
        text
    ]


def test_never_truncates_long_bullets():
    text = "x" * 5000
    assert extract_verbatim_bullets(f"## What went well\n- {text}")["went_well"] == [text]


def test_groups_bullets_by_heading_and_ignores_unrelated_content():
    body = (
        "- before any section\n"
        "  ## WHAT WENT WELL  \n"
        "-not a bullet\n* also not a bullet\n- shipped\n"
        "  ## What did not go well\n- CI failed\n"
        "## What went wrong\n- flaky retry\n"
        "  ## Other notes\n- outside retro sections"
    )
    assert extract_verbatim_bullets(body) == {
        "went_well": ["shipped"],
        "went_wrong": ["CI failed", "flaky retry"],
    }


@pytest.mark.parametrize(
    "body", ["", "- no heading", "## What went well\n## What went wrong"]
)
def test_empty_or_missing_sections(body):
    assert extract_verbatim_bullets(body) == {"went_well": [], "went_wrong": []}


def test_aliases_point_to_same_function():
    assert extract_went_well_and_wrong_bullets is extract_verbatim_bullets
    assert extract_retro_bullets is extract_verbatim_bullets
