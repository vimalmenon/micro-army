import pytest
import retro

from services.mnemosyne.src.models import compact_issue

DAY = "2026-12-19"
REVIEWED_AT = f"{DAY}T01:00:54.451722+00:00"
EVIDENCE = "https://github.com/vimalmenon/micro-army/pull/709"
PASS_IDS = {f"COM-{number}" for number in range(2734, 2747)}
TARGET_IDS = PASS_IDS | {"COM-2748"}


@pytest.fixture
def issues():
    passes = [
        {
            "identifier": identifier,
            "title": f"Story {identifier}",
            "state": "Done",
            "priority": 2,
            "labels": ["agent:mac2"],
            "qa_verdict": "pass",
            "qa_reviewer": "elara",
            "qa_evidence": [EVIDENCE],
            "qa_reviewed_at": REVIEWED_AT,
        }
        for identifier in sorted(PASS_IDS)
    ]
    for issue in passes[:2]:
        issue.update(
            grooming_started_at=f"{DAY}T00:00:00Z",
            grooming_completed_at=f"{DAY}T00:10:00Z",
            started_at=f"{DAY}T00:10:00Z",
            completed_at=f"{DAY}T01:00:00Z",
        )
    return passes + [
        {
            "identifier": "COM-2748",
            "state": "In Progress",
            "priority": 1,
            "reopened": True,
            "qa_cycle_count": 2,
            "qa_verdict": "fail",
            "qa_reviewed_at": REVIEWED_AT,
            "qa_findings": "Retry handling drops the error.",
        },
        {
            "identifier": "COM-2749",
            "qa_verdict": "pass",
            "qa_reviewed_at": "2026-12-18T01:00:54Z",
        },
        {
            "identifier": "COM-2750",
            "qa_verdict": "fail",
            "qa_reviewed_at": "2026-12-20T01:00:54Z",
        },
    ]


def test_daily_qa_metrics_use_issue_review_date(issues):
    report = retro.build_retro_report(issues, day=DAY)
    results = {result["identifier"]: result for result in report["qa_results"]}

    assert (report["qa_pass"], report["qa_fail"]) == (13, 1)
    assert results.keys() == TARGET_IDS
    for identifier in PASS_IDS:
        assert results[identifier]["reviewer_present"] is True
        assert results[identifier]["evidence_present"] is True
    assert report["qa_reviewer_present"] == report["qa_evidence_present"] == 13
    assert report["went_wrong"] == ["COM-2748: Retry handling drops the error."]

    without_qa = retro.build_retro_report(
        [
            {key: value for key, value in issue.items() if not key.startswith("qa_")}
            for issue in issues
        ],
        day=DAY,
    )
    assert without_qa["qa_results"] == []
    assert report["groomed"] == report["completed"] == 2
    assert report["rework"] == 1
    assert report["grooming"] == {"median": 600, "mean": 600}
    assert report["cycle"] == {"median": 3000, "mean": 3000}
    assert report["lane_throughput"] == {"mac2": 2}
    assert report["priority_mix"] == {"P1": 1, "P2": 13}
    for key in (
        "groomed",
        "completed",
        "rework",
        "rework_count",
        "grooming",
        "cycle",
        "grooming_median",
        "grooming_mean",
        "cycle_median",
        "cycle_mean",
        "median_grooming_duration",
        "mean_grooming_duration",
        "median_cycle_duration",
        "mean_cycle_duration",
        "lane_throughput",
        "priority_mix",
    ):
        assert report[key] == without_qa[key]


@pytest.mark.parametrize("with_issue_verdict", [False, True])
def test_daily_qa_metrics_fall_back_to_history(issues, with_issue_verdict):
    compact = [
        {
            key: value
            for key, value in compact_issue(issue).items()
            if not key.startswith("qa_")
        }
        for issue in issues
    ]
    if with_issue_verdict:
        compact[0] = compact_issue(issues[0])
        assert compact[0]["qa_verdict"] == "pass"
        assert compact[0]["qa_reviewed_at"] == REVIEWED_AT

    history = [
        {
            "issue_id": issue["identifier"],
            "field": "qa_verdict",
            "old_value": None,
            "new_value": (
                "pass" if issue["identifier"] == "COM-2750" else issue["qa_verdict"]
            ),
            "actor": "elara",
            "at": issue["qa_reviewed_at"],
            "qa_evidence": issue.get("qa_evidence"),
        }
        for issue in issues
    ]
    if with_issue_verdict:
        history[0].update(new_value="fail", actor="other-reviewer")
    history.append({**history[0], "new_value": "fail", "actor": "other-reviewer"})
    report = retro.build_retro_report(compact, history=history, day=DAY)
    results = {result["identifier"]: result for result in report["qa_results"]}

    assert (report["qa_pass"], report["qa_fail"]) == (13, 1)
    assert len(report["qa_results"]) == len(TARGET_IDS)
    assert results.keys() == TARGET_IDS
    assert report["qa_reviewer_present"] == 14
    assert report["qa_evidence_present"] == 13
    for identifier in TARGET_IDS:
        result = results[identifier]
        assert result["reviewer"] == result["qa_reviewer"] == "elara"
        assert result["reviewer_present"] is True
        assert result["evidence_present"] is (identifier in PASS_IDS)
    assert report["went_well"] == report["went_wrong"] == []


def test_history_qa_aliases_require_valid_dates_for_daily_counts():
    history = [
        {
            "identifier": "COM-1",
            "field": "qa_review",
            "new_value": " Passed ",
            "created_at": REVIEWED_AT,
            "qa_reviewer": "elara",
            "evidence": EVIDENCE,
        },
        {
            "story_id": "COM-2",
            "field": "qa_status",
            "new_value": "FAILED",
            "timestamp": REVIEWED_AT,
            "reviewer": "elara",
        },
        {"issue_id": "COM-3", "field": "qa_verdict", "new_value": "pass"},
        {"issue_id": "COM-4", "field": "qa_verdict", "new_value": "fail", "at": "bad"},
        {
            "issue_id": "COM-5",
            "field": "qa_verdict",
            "new_value": " ",
            "at": REVIEWED_AT,
        },
    ]
    comments = [{"issue_id": "COM-2", "body": "Retry handling needs work."}]
    report = retro.build_retro_report(history=history, comments=comments, day=DAY)

    assert (report["qa_pass"], report["qa_fail"]) == (1, 1)
    assert [
        (result["identifier"], result["status"], result["qa_verdict"])
        for result in report["qa_results"]
    ] == [("COM-1", "pass", "pass"), ("COM-2", "fail", "fail")]
    assert report["qa_reviewer_present"] == 2
    assert report["qa_evidence_present"] == 1
    assert report["went_wrong"] == ["COM-2: Retry handling needs work."]

    undated = retro.build_retro_report(history=history)
    assert (undated["qa_pass"], undated["qa_fail"]) == (2, 2)
