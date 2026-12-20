from collections import UserDict

import pytest

import qa_evidence
from qa_evidence import (
    build_coverage_summary,
    coverage_summary,
    summarize_coverage,
    summarize_module_coverage,
    tally_qa_results,
)


def test_all_modules_pass():
    pairs = [
        ("shared/qa_evidence.py", 92.5),
        ("services/report/src/duration_stats.py", 100.0),
        ("services/report/src/models.py", 72.0),
    ]
    summary = build_coverage_summary(pairs)

    assert summary["overall_status"] == "PASS"
    assert summary["all_passed"] is True
    assert summary["pass_count"] == 3
    assert summary["fail_count"] == 0
    assert summary["passed"] == [module for module, _ in pairs]
    assert summary["modules"] == [
        {
            "module": module,
            "percentage": percentage,
            "line_coverage_percent": percentage,
            "passed": True,
            "status": "PASS",
        }
        for module, percentage in pairs
    ]
    assert summary["below_threshold"] == []
    assert summary["below_threshold_text"] == []


def test_below_threshold_modules_include_measured_percentages():
    pairs = (
        ("shared/qa_evidence.py", 95.0),
        ("services/report/src/main.py", 42.5),
        ("services/report/src/duration_stats.py", 65.0),
    )
    summary = build_coverage_summary(pairs)

    assert [record["status"] for record in summary["modules"]] == [
        "PASS",
        "FAIL",
        "FAIL",
    ]
    assert [record["passed"] for record in summary["modules"]] == [True, False, False]
    assert [
        (record["module"], record["percentage"]) for record in summary["modules"]
    ] == list(pairs)
    assert [record["line_coverage_percent"] for record in summary["modules"]] == [
        95.0,
        42.5,
        65.0,
    ]
    assert summary["below_threshold"] == [
        {
            "module": module,
            "percentage": percentage,
            "line_coverage_percent": percentage,
            "text": f"{module}: {percentage:g}%",
        }
        for module, percentage in pairs[1:]
    ]
    assert summary["below_threshold_text"] == [
        "services/report/src/main.py: 42.5%",
        "services/report/src/duration_stats.py: 65%",
    ]
    assert summary["below_threshold_modules"] == [
        "services/report/src/main.py",
        "services/report/src/duration_stats.py",
    ]
    assert summary["below_threshold_count"] == 2
    assert summary["overall_status"] == "FAIL"
    assert summary["all_passed"] is False
    assert summary["failed"] == [
        "services/report/src/main.py",
        "services/report/src/duration_stats.py",
    ]


def test_exact_threshold_passes():
    pairs = [("exact.py", 70), ("below.py", 69.999), ("above.py", 70.001)]
    summary = build_coverage_summary(pair for pair in pairs)

    assert [record["status"] for record in summary["modules"]] == [
        "PASS",
        "FAIL",
        "PASS",
    ]
    assert summary["below_threshold_modules"] == ["below.py"]
    percentage = summary["modules"][0]["percentage"]
    assert isinstance(percentage, float)
    assert percentage == 70.0


@pytest.mark.parametrize("mapping_type", [dict, UserDict])
def test_mapping_input_and_threshold_override(mapping_type):
    percentages = mapping_type({"a.py": 80, "b.py": 60})

    default = build_coverage_summary(percentages)
    assert default["threshold"] == default["threshold_percent"] == 70.0
    assert default["passed"] == ["a.py"]
    assert default["failed"] == ["b.py"]

    raised = build_coverage_summary(percentages, threshold=80)
    assert raised["threshold"] == raised["threshold_percent"] == 80.0
    assert raised["passed"] == ["a.py"]
    assert raised["failed"] == ["b.py"]
    assert raised["below_threshold_text"] == ["b.py: 60%"]

    lowered = build_coverage_summary(percentages, threshold=60)
    assert lowered["passed"] == ["a.py", "b.py"]
    assert lowered["failed"] == []


def test_empty_input_passes():
    summary = build_coverage_summary([])

    assert summary["modules"] == []
    assert summary["below_threshold"] == []
    assert summary["below_threshold_text"] == []
    assert summary["pass_count"] == 0
    assert summary["fail_count"] == 0
    assert summary["overall_status"] == "PASS"
    assert summary["all_passed"] is True


def test_summary_is_independent_of_qa_result_tally(monkeypatch):
    assert summarize_coverage is build_coverage_summary
    assert coverage_summary is build_coverage_summary
    assert summarize_module_coverage is build_coverage_summary

    def unexpected_tally(*args, **kwargs):
        raise AssertionError("coverage summaries must not call tally_qa_results")

    monkeypatch.setattr(qa_evidence, "tally_qa_results", unexpected_tally)

    summary = build_coverage_summary([("a.py", 75.5), ("b.py", 62)])
    assert [record["percentage"] for record in summary["modules"]] == [75.5, 62.0]
    assert summary["overall_status"] == "FAIL"


def test_qa_result_tally_still_counts_pass_and_fail_records():
    assert tally_qa_results(
        [{"status": "pass"}, {"status": "fail"}, {"status": "unknown"}]
    ) == (1, 1)


@pytest.mark.parametrize(
    "module, percentage", [("", 80), (None, 80), ("a.py", "n/a"), ("a.py", True)]
)
def test_rejects_invalid_module_measurements(module, percentage):
    with pytest.raises(ValueError):
        build_coverage_summary([(module, percentage)])
