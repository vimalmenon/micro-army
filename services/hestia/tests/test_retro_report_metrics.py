import asyncio
import re
from unittest.mock import AsyncMock

import main
import pytest
import retro

DAY = "2026-12-18"
PREVIOUS_DAY = "2026-12-17"
COMMENT = "  Shipped —  cleanly\t\n    on the first try.  "
FINDINGS = "  Missing  evidence —\t" + "x" * 240 + "  "
EVIDENCE = "https://example.com/qa"


def _timings(day, grooming_hours, cycle_hours):
    return {
        "grooming_started_at": f"{day}T00:00:00Z",
        "grooming_completed_at": f"{day}T{grooming_hours:02}:00:00Z",
        "started_at": f"{day}T00:00:00Z",
        "completed_at": f"{day}T{cycle_hours:02}:00:00Z",
    }


@pytest.fixture
def records():
    issues = [
        {
            "identifier": "COM-1",
            **_timings(DAY, 1, 2),
            "labels": ["agent:elara"],
            "priority": " p2 ",
            "qa_verdict": "pass",
            "qa_reviewed_at": DAY,
            "qa_reviewer": "analyst",
            "qa_evidence": ["attachment", EVIDENCE, "https://example.com/other"],
        },
        {
            "identifier": "COM-2",
            **_timings(DAY, 3, 6),
            "labels": ["agent:elara"],
            "priority": 0,
            "qa_verdict": "fail",
            "qa_evidence": ("file:///tmp/log", ""),
            "qa_cycles": ["fail", "fail"],
        },
        {"identifier": "COM-3", "labels": ["agent:macbook"], "priority": 4},
        {
            "identifier": "COM-4",
            **_timings(PREVIOUS_DAY, 18, 20),
            "labels": ["agent:previous"],
            "priority": "P1",
            "qa_verdict": "pass",
            "qa_reviewed_at": PREVIOUS_DAY,
            "qa_findings": "Old findings",
        },
    ]
    timestamps = [
        {"identifier": "COM-1", **_timings(DAY, 15, 20), "priority": 3},
        {"identifier": "COM-3", **_timings(DAY, 8, 16)},
        {"identifier": "COM-5", "priority": "P3"},
    ]
    history = [
        {
            "issue_id": "COM-1",
            "field": "state",
            "old_value": "Done",
            "new_value": "Todo",
            "at": DAY,
        },
        {
            "issue_id": "COM-4",
            "field": "state",
            "old_value": "Done",
            "new_value": "Todo",
            "at": PREVIOUS_DAY,
        },
        {"issue_id": "COM-3", "field": "qa_verdict", "new_value": "fail", "at": DAY},
        {"issue_id": "COM-3", "field": "qa_verdict", "new_value": "pass", "at": DAY},
        {
            "issue_id": "COM-4",
            "field": "qa_status",
            "created_at": PREVIOUS_DAY,
        },
        {"issue_id": "COM-4", "field": "qa_review", "timestamp": DAY},
    ]
    return issues, timestamps, history


def test_day_metrics_use_unique_pairs_and_filter_history_and_qa(records):
    issues, timestamps, history = records
    report = retro.build_retro_report(
        iter(issues), iter(history), day=DAY, timestamps=iter(timestamps)
    )

    assert (report["groomed"], report["completed"]) == (3, 3)
    assert report["grooming"] == {"median": 10800, "mean": 14400}
    assert report["cycle"] == {"median": 21600, "mean": 28800}
    for prefix in ("grooming", "cycle"):
        for stat in ("median", "mean"):
            assert report[f"{prefix}_{stat}"] == report[f"{stat}_{prefix}_duration"]
            assert report[f"{prefix}_{stat}"] == report[prefix][stat]
    assert (report["qa_pass"], report["qa_fail"]) == (1, 2)
    assert [
        (
            entry["identifier"],
            entry["evidence_url"],
            entry["reviewer_present"],
            entry["evidence_present"],
        )
        for entry in report["qa_results"]
    ] == [
        ("COM-1", EVIDENCE, True, True),
        ("COM-2", "file:///tmp/log", False, False),
        ("COM-3", None, False, False),
    ]
    assert (report["qa_reviewer_present"], report["qa_evidence_present"]) == (1, 1)
    assert report["rework"] == report["rework_count"] == 3
    assert list(report["lane_throughput"].items()) == [("elara", 2), ("macbook", 1)]
    assert report["priority_mix"] == {"P0": 1, "P1": 1, "P2": 1, "P3": 1, "P4": 1}
    assert report["went_well"] == report["went_wrong"] == []
    assert report["line"] == "no data"
    assert report["no_data"] is False


def test_verbatim_bullets_keep_order_and_cite_stories():
    raw_verdict = "  Approved COM-4 — all  good.\t "
    qa_text = "  Passed with\tcoverage — nice.  "
    issues = [
        {"identifier": "COM-2", "qa_verdict": "fail", "qa_findings": FINDINGS},
        {"identifier": "COM-3", "qa_verdict_text": qa_text},
        {"qa_verdict": raw_verdict},
        {"qa_findings": "Unattributed findings"},
    ]
    comments = [
        {"issue_id": "COM-1", "body": f"## What went well\n- {COMMENT}\n-  "},
        {"identifier": "COM-2", "message": "Retest pending."},
        {"text": "COM-5 failed again."},
        {"issue_id": "COM-6", "body": "Old comment", "at": PREVIOUS_DAY},
        {"story_id": "COM-2", "body": FINDINGS},
        {"body": "Unattributed comment"},
    ]
    report = retro.build_retro_report(
        issues, comments=comments, day=DAY, timestamps=issues
    )

    assert report["went_well"] == [
        f"COM-1: {COMMENT}",
        f"COM-3: {qa_text}",
        raw_verdict,
    ]
    assert report["went_wrong"] == [
        "COM-2: Retest pending.",
        "COM-5 failed again.",
        f"COM-2: {FINDINGS}",
    ]
    assert all(
        re.search(r"\b[A-Z][A-Z0-9]*-\d+\b", bullet)
        for bullet in report["went_well"] + report["went_wrong"]
    )
    assert report["line"] == ""
    assert report["no_data"] is True  # No lifecycle counts; source text still exists.
    payload_metrics = main.build_retro_story_payload(report)["description"].split(
        "\n\n", 1
    )[0]
    assert "- no data" not in payload_metrics.splitlines()


def test_empty_day_has_explicit_no_data():
    report = retro.build_retro_report(day=DAY)
    assert report["no_data"] is True
    assert report["line"] == "no data"
    assert report["went_well"] == report["went_wrong"] == []


def test_main_report_surfaces_metrics_and_verbatim_bullets(records, monkeypatch):
    issues, timestamps, history = records
    issues[1]["qa_findings"] = FINDINGS
    for name, value in {
        "get_issues": issues,
        "get_issue_history": history,
        "get_issue_comments": [{"issue_id": "COM-1", "body": COMMENT}],
        "get_issue_timestamps": timestamps,
        "get_qa_verdict": [],
        "get_qa_reviewer": [],
        "get_qa_evidence": [],
        "get_labels": [],
        "get_priority": None,
    }.items():
        monkeypatch.setattr(main.mnemosyne_client, name, AsyncMock(return_value=value))

    report = asyncio.run(main.build_retro_report(DAY))
    expected_metrics = {
        "groomed": 3,
        "completed": 3,
        "median_grooming_duration": 10800.0,
        "mean_grooming_duration": 14400.0,
        "median_cycle_duration": 21600.0,
        "mean_cycle_duration": 28800.0,
        "qa_pass": 1,
        "qa_fail": 2,
        "qa_reviewer_present": 1,
        "qa_evidence_present": 1,
        "rework": 3,
        "rework_count": 3,
        "lane_throughput": {"elara": 2, "macbook": 1},
        "priority_mix": {"P2": 1, "P0": 1, "P4": 1, "P1": 1, "P3": 1},
    }
    assert {key: report["metrics"][key] for key in expected_metrics} == expected_metrics
    assert report["went_well"] == [f"COM-1: {COMMENT}"]
    assert report["went_wrong"] == [f"COM-2: {FINDINGS}"]

    description = main.build_retro_story_description(report)
    assert {
        "- Groomed: 3",
        "- Completed: 3",
        "- QA pass: 1",
        "- QA fail: 2",
        "- Median grooming duration: 10800.0",
        "- Mean grooming duration: 14400.0",
        "- Median cycle duration: 21600.0",
        "- Mean cycle duration: 28800.0",
        "- Rework count: 3",
        "- QA reviewer present: 1",
        "- QA evidence present: 1",
        "- Lane throughput: elara=2, macbook=1",
        "- Priority mix: P0=1, P1=1, P2=1, P3=1, P4=1",
    } <= set(description.splitlines())
    payload_description = main.build_retro_story_payload(report, day=DAY)["description"]
    for key, value in expected_metrics.items():
        assert f"- {key}: {report['metrics'][key]}" in payload_description.splitlines()
    for rendered in (description, payload_description):
        assert f"- COM-1: {COMMENT}\n" in rendered
        assert f"- COM-2: {FINDINGS}\n" in rendered
