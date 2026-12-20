import pytest

import main
import retro

DAY = "2026-12-18"
TITLE = "  Ship Retro — with  double  spaces  "
FINDINGS = "  Missing evidence —  tab\tand  spaces.  "
REVIEWER = " Analyst X "

FIXTURE_WENT_WELL = [f"COM-1: QA pass by {REVIEWER} — {TITLE}"]
FIXTURE_WENT_WRONG = [
    f"COM-2: QA fail — {FINDINGS}",
    "COM-3: QA fail",
    "COM-2: reworked (back to In Progress)",
]

ISSUES = [
    {
        "identifier": "COM-1",
        "title": TITLE,
        "qa_verdict": "pass",
        "qa_reviewer": REVIEWER,
        "qa_reviewed_at": DAY,
    },
    {
        "identifier": "COM-2",
        "title": "Fix",
        "qa_verdict": "fail",
        "qa_reviewed_at": DAY,
        "qa_findings": FINDINGS,
    },
    {"identifier": "COM-3", "qa_verdict": "fail", "qa_reviewed_at": DAY},
]
HISTORY = [
    {
        "issue_id": "COM-2",
        "field": "state",
        "old_value": "In Review",
        "new_value": "In Progress",
        "at": f"{DAY}T10:00:00Z",
    }
]


def test_build_retro_report_bullets_match_fixture_text_verbatim():
    report = retro.build_retro_report(ISSUES, HISTORY, day=DAY)

    assert report["went_well"] == FIXTURE_WENT_WELL
    assert report["went_wrong"] == FIXTURE_WENT_WRONG
    assert report["went_well"][0] == (
        "COM-1: QA pass by  Analyst X  —   Ship Retro — with  double  spaces  "
    )
    assert TITLE in report["went_well"][0]
    assert FINDINGS in report["went_wrong"][0]
    assert "\t" in report["went_wrong"][0]


def test_build_retro_story_description_preserves_fixture_bullet_text_verbatim():
    report = {
        "groomed": 1,
        "completed": 1,
        "qa_pass": 1,
        "qa_fail": 2,
        "went_well": FIXTURE_WENT_WELL,
        "went_wrong": FIXTURE_WENT_WRONG,
    }

    description = main.build_retro_story_description(report)
    lines = description.splitlines()

    assert f"- {FIXTURE_WENT_WELL[0]}" in lines
    assert f"- {FIXTURE_WENT_WRONG[0]}" in lines
    assert f"- {FIXTURE_WENT_WRONG[1]}" in lines
    assert f"- {FIXTURE_WENT_WRONG[2]}" in lines
    assert description.endswith("\n")
