import inspect
from datetime import date, datetime

import pytest
import retro

DAY = "2026-12-18"
PREVIOUS_DAY = "2026-12-17"
EMPTY_METRICS = {
    "grooming": {"median": None, "mean": None},
    "cycle": {"median": None, "mean": None},
    "grooming_median": None,
    "grooming_mean": None,
    "cycle_median": None,
    "cycle_mean": None,
    "median_grooming_duration": None,
    "mean_grooming_duration": None,
    "median_cycle_duration": None,
    "mean_cycle_duration": None,
    "qa_pass": 0,
    "qa_fail": 0,
    "qa_results": [],
    "qa_reviewer_present": 0,
    "qa_evidence_present": 0,
    "rework": 0,
    "rework_count": 0,
    "lane_throughput": {},
    "priority_mix": {},
}


def test_build_retro_report_is_annotated_with_docstring():
    helper = retro.build_retro_report
    assert callable(helper)
    signature = inspect.signature(helper)
    assert all(
        parameter.annotation is not inspect.Parameter.empty
        for parameter in signature.parameters.values()
    )
    assert signature.return_annotation is not inspect.Signature.empty
    docstring = inspect.getdoc(helper)
    assert docstring and all(
        word in docstring for word in ("day", "groomed", "completed")
    )


def test_counts_only_issues_from_requested_day():
    issues = [
        {
            "identifier": "COM-1",
            "grooming_completed_at": f"{DAY}T08:00:00Z",
            "completed_at": f"{PREVIOUS_DAY}T23:00:00-02:00",
        },
        {
            "identifier": "COM-2",
            "grooming_completed_at": f"{PREVIOUS_DAY}T08:00:00Z",
            "completed_at": f"{DAY}T12:00:00Z",
        },
    ]

    for day in (DAY, PREVIOUS_DAY):
        assert retro.build_retro_report(
            issues=issues, history=[], comments=[], day=day
        ) == {
            **EMPTY_METRICS,
            "day": day,
            "groomed": 1,
            "completed": 1,
            "no_data": False,
            "line": "no data",
            "went_well": [],
            "went_wrong": [],
            "lane_throughput": {"homelab": 1},
        }

    assert retro.build_retro_report(issues=issues, day="2026-12-16") == {
        **EMPTY_METRICS,
        "day": "2026-12-16",
        "groomed": 0,
        "completed": 0,
        "no_data": True,
        "line": "no data",
        "went_well": [],
        "went_wrong": [],
    }


def test_counts_use_timestamps_and_dedupe_issues():
    issues = [
        {"identifier": "COM-1", "grooming_completed_at": DAY, "completed_at": DAY},
        {
            "identifier": "COM-2",
            "grooming_completed_at": PREVIOUS_DAY,
            "completed_at": PREVIOUS_DAY,
        },
    ]
    timestamps = [
        *issues,
        {
            "identifier": "COM-3",
            "grooming_completed_at": [],
            "completed_at": f"{DAY}bad",
        },
        None,
    ]

    for records in ([], issues):
        report = retro.build_retro_report(
            issues=records, timestamps=timestamps, day=DAY
        )
        assert (report["groomed"], report["completed"]) == (1, 1)


def test_history_events_filtered_by_day():
    history = [
        {
            "issue_id": "COM-1",
            "field": "state",
            "old_value": "Grooming",
            "new_value": "Todo",
            "at": f"{DAY}T08:00:00Z",
        },
        {
            "issue_id": "COM-1",
            "field": "state",
            "old_value": "In Progress",
            "new_value": "Done",
            "at": f"{DAY}T12:00:00Z",
        },
        {
            "issue_id": "COM-2",
            "field": "state",
            "old_value": "In Progress",
            "new_value": "Done",
            "at": f"{PREVIOUS_DAY}T12:00:00Z",
        },
    ]

    report = retro.build_retro_report(history=history, day=DAY)
    assert (report["groomed"], report["completed"]) == (1, 1)

    report = retro.build_retro_report(history=history, day=PREVIOUS_DAY)
    assert (report["groomed"], report["completed"]) == (0, 1)


def test_history_timestamp_fields_dedupe_with_other_sources():
    issues = [{"identifier": "COM-1", "groomed_at": DAY}]
    timestamps = [{"identifier": "COM-1", "done_at": DAY}]
    history = [
        {"issue_id": "COM-1", "field": "groomed_at", "new_value": DAY},
        {"identifier": "COM-1", "field": "done_at", "created_at": DAY},
        {"identifier": "COM-2", "field": "grooming_completed", "timestamp": DAY},
        {"issue_id": "COM-2", "field": "completed", "new_value": DAY},
        {
            "issue_id": "COM-3",
            "field": "completed",
            "at": PREVIOUS_DAY,
            "new_value": DAY,
        },
        {"issue_id": "COM-4", "field": "completed", "at": "invalid", "new_value": DAY},
        {"issue_id": "COM-5", "field": "state", "old_value": "Grooming", "at": DAY},
    ]

    report = retro.build_retro_report(issues, history, day=DAY, timestamps=timestamps)
    assert (report["groomed"], report["completed"]) == (2, 2)


@pytest.mark.parametrize(
    "day", [date(2026, 12, 18), datetime(2026, 12, 18, 23), f"{DAY}T23:00:00Z"]
)
def test_normalizes_day_and_counts_anonymous_records_individually(day):
    issues = [{"grooming_completed": date(2026, 12, 18), "completed": DAY}] * 2
    report = retro.build_retro_report(issues=issues, day=day)

    assert report["day"] == DAY
    assert (report["groomed"], report["completed"]) == (2, 2)


@pytest.mark.parametrize("day", [None, "", "invalid"])
def test_missing_or_invalid_day_does_not_match_missing_timestamps(day):
    report = retro.build_retro_report(issues=[{"identifier": "COM-1"}], day=day)

    assert report["day"] is None
    assert (report["groomed"], report["completed"]) == (0, 0)


def test_empty_day_keeps_no_data_line():
    assert retro.build_retro_report([], [], [], day=DAY) == {
        **EMPTY_METRICS,
        "day": DAY,
        "groomed": 0,
        "completed": 0,
        "no_data": True,
        "line": "no data",
        "went_well": [],
        "went_wrong": [],
    }
