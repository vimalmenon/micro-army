import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main
from models import Report

FAKE_STATS = {
    "median_grooming_duration": 3600.0,
    "mean_grooming_duration": 5400.0,
    "median_cycle_duration": 7200.0,
    "mean_cycle_duration": 9000.0,
}


def test_report_model_has_four_duration_fields_with_none_defaults():
    report = Report()
    for field in FAKE_STATS:
        assert field in Report.model_fields
        assert getattr(report, field) is None


def test_handler_delegates_to_duration_statistics_helper_and_populates_fields():
    records = [{"grooming_started_at": "x"}]
    stats_helper = AsyncMock(return_value=FAKE_STATS)
    with patch.object(main, "compute_duration_stats", stats_helper):
        result = asyncio.run(main.generate_report(records))

    stats_helper.assert_awaited_once_with(records)
    assert isinstance(result, Report)
    assert result.model_dump(include=set(FAKE_STATS)) == FAKE_STATS


def test_generate_report_logs_info_on_success(caplog):
    with (
        patch.object(main, "compute_duration_stats", AsyncMock(return_value={})),
        caplog.at_level(logging.INFO, logger="main"),
    ):
        result = asyncio.run(main.generate_report([]))

    assert all(getattr(result, field) is None for field in FAKE_STATS)
    assert any(
        record.levelno == logging.INFO and "Generated report" in record.getMessage()
        for record in caplog.records
    )


def test_generate_report_malformed_timestamp_helper_exception_logs_error_and_fails_soft(
    caplog,
):
    helper = AsyncMock(side_effect=ValueError("bad timestamp"))
    with (
        patch.object(main, "compute_duration_stats", helper),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(
            main.generate_report([{"grooming_started_at": "not-a-date"}])
        )

    assert all(getattr(result, field) is None for field in FAKE_STATS)
    assert any(
        record.levelno == logging.ERROR
        and "Failed to compute report duration statistics" in record.getMessage()
        and "bad timestamp" in record.getMessage()
        for record in caplog.records
    )


def test_generate_report_accepts_null_stats_from_sync_helper_for_malformed_timestamps():
    result = asyncio.run(main.generate_report([{"grooming_started_at": "not-a-date"}]))

    assert all(getattr(result, field) is None for field in FAKE_STATS)


def test_route_returns_report_with_duration_fields():
    with (
        patch.object(
            main, "compute_duration_stats", AsyncMock(return_value=FAKE_STATS)
        ),
        TestClient(main.app) as client,
    ):
        response = client.get("/report")

    assert response.status_code == 200
    payload = response.json()
    assert {field: payload[field] for field in FAKE_STATS} == FAKE_STATS


def test_build_report_helper_is_typed_documented_and_aliased():
    assert inspect.iscoroutinefunction(main.build_report)
    signature = inspect.signature(main.build_report)
    assert all(
        param.annotation is not inspect.Parameter.empty
        for param in signature.parameters.values()
    )
    assert signature.return_annotation is not inspect.Signature.empty
    assert inspect.getdoc(main.build_report)
    assert main.generate_report is main.build_report


def test_get_report_handler_delegates_to_build_report_and_awaits_helper():
    build_mock = AsyncMock(return_value=Report(**FAKE_STATS))
    with patch.object(main, "build_report", build_mock), TestClient(main.app) as client:
        response = client.get("/report")

    build_mock.assert_awaited_once_with()
    assert response.status_code == 200
    payload = response.json()
    assert {field: payload[field] for field in FAKE_STATS} == FAKE_STATS


def test_build_report_awaits_duration_helper_and_preserves_non_duration_defaults():
    records = [{"grooming_started_at": "x"}]
    stats_helper = AsyncMock(return_value=FAKE_STATS)
    with patch.object(main, "compute_duration_stats", stats_helper):
        result = asyncio.run(main.build_report(records))

    stats_helper.assert_awaited_once_with(records)
    assert result.model_dump(include=set(FAKE_STATS)) == FAKE_STATS
    assert result.day is None
    assert result.groomed == 0
    assert result.completed == 0
    assert result.no_data is False
    assert result.line == ""
    assert result.metrics == {}
    assert result.bullets == []
    assert result.qa_pass == 0
    assert result.qa_fail == 0
    assert result.qa_results == []


# --- Coverage for duration_stats transition and boundary branches ---
from datetime import datetime, timezone  # noqa: E402

import pytest  # noqa: E402

import duration_stats as ds  # noqa: E402


def test_bare_asyncio_runner_exercises_empty_and_none_timestamp_statistics():
    async def run():
        return ds.compute_duration_stats(
            [
                {"grooming_started_at": None, "grooming_completed_at": None},
                {"started_at": "", "completed_at": "2026-12-20T10:00:00Z"},
                "not-a-mapping",
            ]
        )

    result = asyncio.run(run())

    assert result == {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": None,
        "mean_cycle_duration": None,
    }


@pytest.mark.parametrize(
    ("value", "expected_present"),
    [
        ("  ", False),
        ("2026-12-20T10:00:00Z", True),
        (datetime(2026, 12, 20, tzinfo=timezone.utc), True),
        (12345, False),
        ("not-a-date", False),
    ],
)
def test_parse_iso_handles_boundary_timestamp_values(value, expected_present):
    parsed = ds._parse_iso(value)
    assert (parsed is not None) is expected_present


@pytest.mark.parametrize(
    ("pair", "expected"),
    [
        (("2026-12-20T10:00:00Z", "2026-12-20T11:00:00Z"), 3600.0),
        (("2026-12-20T10:00:00", "2026-12-20T11:00:00Z"), None),  # naive vs aware
        ((None, "2026-12-20T11:00:00Z"), None),
        (("2026-12-20T10:00:00Z", None), None),
    ],
)
def test_duration_seconds_boundaries_and_type_error_are_fail_soft(pair, expected):
    assert ds._duration_seconds(*pair) == expected


def test_compute_duration_stats_pair_iterables_and_malformed_pairs():
    result = ds.compute_duration_stats(
        grooming_pairs=[
            ("2026-12-20T10:00:00Z", "2026-12-20T10:10:00Z"),
            ("bad", None),
            ("only-one",),
            "not-a-pair",
        ],
        cycle_pairs=[
            ("2026-12-20T10:00:00Z", "2026-12-20T12:00:00Z"),
            ("2026-12-20T10:00:00Z", "2026-12-20T13:00:00Z"),
            (None, None),
        ],
    )

    assert result == {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": 9000.0,
        "mean_cycle_duration": 9000.0,
    }


def test_median_mean_non_numeric_values_fail_soft():
    assert ds._median_mean(["a", "b"]) == (None, None)


def test_source_texts_handles_strings_mappings_sequences_and_other_values():
    assert ds._source_texts("  comment  ") == ["  comment  "]
    assert ds._source_texts("   ") == []
    assert ds._source_texts({"a": "one", "b": ["two", {"c": "three"}]}) == [
        "one",
        "two",
        "three",
    ]
    assert ds._source_texts(("alpha", None, "", "beta")) == ["alpha", "beta"]
    assert ds._source_texts(42) == []


def test_apply_no_data_line_branches():
    assert ds.apply_no_data_line() == ["no data"]
    assert ds.apply_no_data_line([" ", "bulleted"]) == ["no data"]
    assert ds.apply_no_data_line(["given"], comment_text="comment") == ["given"]
    assert ds.apply_no_data_line([], comment_text=["c1", "  "]) == ["c1"]
    assert ds.apply_no_data_line(None, qa_verdict_text={"verdict": "pass"}) == ["pass"]
    assert ds.apply_no_data_line(["b"], qa_verdict_text="verdict") == ["b"]


def test_render_day_bullets_all_source_forms_and_empty_day():
    assert ds.render_day_bullets() == ["no data"]
    assert ds.render_day_bullets("not-a-map") == ["no data"]
    assert ds.render_day_bullets({"comments": ["nice"]}) == [
        "comment: nice"
    ] or ds.render_day_bullets({"comments": ["nice"]}) == ["nice"]
    assert ds.render_day_bullets({"comment_text": "note"}) == [
        "comment: note"
    ] or ds.render_day_bullets({"comment_text": "note"}) == ["note"]
    assert ds.render_day_bullets({"comment": "note"}) == [
        "comment: note"
    ] or ds.render_day_bullets({"comment": "note"}) == ["note"]
    assert ds.render_day_bullets({"qa_verdicts": [{"verdict": "pass"}]}) == ["pass"]
    assert ds.render_day_bullets({"qa_verdict_text": "passed"}) == ["passed"]
    assert ds.render_day_bullets({"qa_verdict": "fail"}) == ["fail"]
    assert ds.render_day_bullets({"bullets": ["kept"]}, comments="c") == ["kept"]
    assert ds.render_day_bullets(comments="c") == ["c"]
    assert ds.render_day_bullets(qa_verdicts="qa") == ["qa"]
    assert ds.render_day_bullets(bullets=["b"], qa_verdicts="qa") == ["b"]


def test_lane_throughput_branch_variants():
    records = [
        {"labels": ["agent:mac3"]},
        {"labels": ["agent:"]},
        {"agent_label": None},
        {"agent": "agent:mac2"},
        {"agent": 7},
        {"assigned_agent": "  mac4  "},
        {"lane": ""},
        "agent:mac5",
        "",
        42,
    ]
    assert ds.build_lane_throughput(records) == {
        "mac3": 1,
        "unassigned": 5,
        "mac2": 1,
        "7": 1,
        "mac4": 1,
        "mac5": 1,
    }
    assert ds.build_lane_throughput() == {}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, True),
        (False, False),
        (1, True),
        (0, False),
        ("yes", True),
        ("off", False),
        (None, False),
    ],
)
def test_flag_is_set_value_forms(value, expected):
    assert ds._flag_is_set(value) is expected


def test_rework_count_branches():
    assert ds.build_rework_count({"story_id": "COM-1", "reopened": True}) == 1
    assert ds.build_rework_count({"identifier": "COM-2", "reopen_count": 1}) == 1
    assert ds.build_rework_count({"issue_id": "COM-3", "reopens": ["r"]}) == 1
    assert ds.build_rework_count({"id": 4, "reopened": "yes"}) == 1
    assert ds.build_rework_count({"story_id": "COM-5", "qa_cycles": ["p", "f"]}) == 1
    assert ds.build_rework_count({"story_id": "COM-6", "qa_cycle": 2}) == 1
    assert ds.build_rework_count({"story_id": "COM-7", "qa_cycle_count": 2}) == 1
    assert ds.build_rework_count({"story_id": "COM-8", "qa_pass": 1, "qa_fail": 1}) == 1
    assert (
        ds.build_rework_count(
            {"story_id": "COM-9", "qa_cycles": [], "qa_cycle_count": 0}
        )
        == 0
    )
    assert ds.build_rework_count({"story_id": "COM-10", "qa_cycles": ["only-one"]}) == 0
    assert ds.build_rework_count({"reopened": True}) == 0
    assert ds.build_rework_count(["not-a-mapping"]) == 0
    assert (
        ds.build_rework_count(
            [
                {"story_id": "COM-1", "reopened": True},
                {"identifier": "COM-1", "reopened": True},
            ]
        )
        == 1
    )
    assert ds.build_rework_count() == 0


def test_priority_mix_unknown_forms_and_non_mapping_records():
    records = [
        {"priority": "p2"},
        {"priority": "p9"},
        {"priority": "7"},
        {"priority": 6},
        {"priority": None},
        {"priority": True},
        {"priority": "  "},
        {"priority": {"nested": 1}},
        "P1",
        None,
    ]
    assert ds.build_priority_mix(records) == {
        "P2": 1,
        "P9": 1,
        "7": 1,
        "6": 1,
        "{'nested': 1}": 1,
        "P1": 1,
    }
