import main
import retro

DAY = "2026-12-18"
TITLE = "  Ship Retro — with  double  spaces  "
FINDINGS = "  Missing evidence —  tab\tand  spaces.  "
REVIEWER = " Analyst X "

FIXTURE_WENT_WELL = ["COM-7: shipped cleanly"]
FIXTURE_WENT_WRONG = ["COM-8: CI flaked", f"COM-2: {FINDINGS}"]

COMMENTS = [
    {
        "issue_id": "COM-7",
        "body": "## What went well\n- COM-7: shipped cleanly\n"
        "## What did not go well\n- COM-8: CI flaked",
    }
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
    report = retro.build_retro_report(ISSUES, HISTORY, COMMENTS, day=DAY)

    assert report["went_well"] == FIXTURE_WENT_WELL
    assert report["went_wrong"] == FIXTURE_WENT_WRONG
    assert report["rework"] == 1
    bullets = report["went_well"] + report["went_wrong"]
    assert not any(
        "QA pass by" in bullet or "reworked (" in bullet for bullet in bullets
    )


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
    assert description.endswith("\n")
