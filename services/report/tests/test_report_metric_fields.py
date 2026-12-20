"""Tests for the report metric fields: rework_count, lane_throughput, priority_mix."""

from __future__ import annotations

from models import DailyReport, Report, ReportModel, RetroReport


def test_report_exposes_new_metric_fields_with_empty_defaults():
    report = Report()
    assert "rework_count" in Report.model_fields
    assert "lane_throughput" in Report.model_fields
    assert "priority_mix" in Report.model_fields
    assert report.rework_count == 0
    assert report.lane_throughput == {}
    assert report.priority_mix == {}
    assert isinstance(report.rework_count, int)
    assert isinstance(report.lane_throughput, dict)
    assert isinstance(report.priority_mix, dict)


def test_report_metric_dict_defaults_are_not_shared_between_instances():
    first = Report()
    second = Report()
    first.lane_throughput["mac4"] = 1
    first.priority_mix["P2"] = 1
    assert second.lane_throughput == {}
    assert second.priority_mix == {}
    assert first.lane_throughput is not second.lane_throughput
    assert first.priority_mix is not second.priority_mix


def test_report_accepts_explicit_metric_values_and_round_trips():
    report = Report(
        rework_count=4,
        lane_throughput={"mac2": 2, "mac4": 3},
        priority_mix={"P1": 1, "P2": 2},
    )
    assert report.rework_count == 4
    assert report.lane_throughput == {"mac2": 2, "mac4": 3}
    assert report.priority_mix == {"P1": 1, "P2": 2}

    dumped = report.model_dump()
    assert dumped["rework_count"] == 4
    assert dumped["lane_throughput"] == {"mac2": 2, "mac4": 3}
    assert dumped["priority_mix"] == {"P1": 1, "P2": 2}

    restored = Report.model_validate(dumped)
    assert restored == report


def test_existing_payloads_without_new_fields_still_validate():
    legacy_payload = {
        "day": "2026-12-18",
        "groomed": 2,
        "completed": 1,
        "no_data": False,
        "line": "",
        "metrics": {"groomed": 2},
        "bullets": [],
        "qa_pass": 1,
        "qa_fail": 0,
        "qa_results": [],
        "median_grooming_duration": 1.5,
        "mean_grooming_duration": 1.5,
        "median_cycle_duration": 2.5,
        "mean_cycle_duration": 2.5,
    }
    report = Report.model_validate(legacy_payload)
    assert report.day == "2026-12-18"
    assert report.groomed == 2
    assert report.completed == 1
    assert report.bullets == []
    assert report.median_grooming_duration == 1.5
    assert report.rework_count == 0
    assert report.lane_throughput == {}
    assert report.priority_mix == {}

    minimal = Report(day="2026-12-20")
    assert minimal.rework_count == 0
    assert minimal.lane_throughput == {}
    assert minimal.priority_mix == {}


def test_report_aliases_expose_the_new_fields():
    for model in (Report, ReportModel, DailyReport, RetroReport):
        fields = model.model_fields
        assert "rework_count" in fields
        assert "lane_throughput" in fields
        assert "priority_mix" in fields
    assert ReportModel is Report
    assert DailyReport is Report
    assert RetroReport is Report
