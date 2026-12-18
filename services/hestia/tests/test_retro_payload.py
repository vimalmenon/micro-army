"""Tests for the daily retro Clio story payload."""

import inspect
from datetime import date, datetime, timezone

import main
import pytest
import retro


def test_build_retro_story_payload_is_typed_and_documented():
    builder = main.build_retro_story_payload
    assert callable(builder)
    assert inspect.getdoc(builder)
    signature = inspect.signature(builder)
    for name in ("report", "day", "now"):
        assert signature.parameters[name].annotation is not inspect.Parameter.empty
    assert signature.return_annotation is not inspect.Signature.empty


def test_payload_uses_current_day_title_label_and_equal_iso_timestamps():
    expected_title = f"Retro — {date.today().isoformat()}"
    payload = main.build_retro_story_payload(
        {
            "groomed": 2,
            "completed": 1,
            "went_well": ["COM-1 shipped"],
            "went_wrong": ["COM-2 blocked"],
        }
    )

    assert payload["title"] == expected_title
    assert payload["labels"] == ["retro:daily"]
    assert payload["created_at"] == payload["updated_at"]
    for key in ("created_at", "updated_at"):
        assert datetime.fromisoformat(payload[key]).tzinfo is not None


def test_payload_accepts_explicit_day_and_now():
    fixed_day = date(2026, 12, 18)
    fixed_now = datetime(2026, 12, 18, 12, 30, tzinfo=timezone.utc)
    payload = main.build_retro_story_payload({}, day=fixed_day, now=fixed_now)
    assert payload["title"] == "Retro — 2026-12-18"
    assert payload["created_at"] == payload["updated_at"] == fixed_now.isoformat()
    assert payload == main.build_retro_story_payload(
        {}, day=fixed_day.isoformat(), now=fixed_now.replace(tzinfo=None)
    )


@pytest.mark.parametrize("day", [date(2026, 12, 18), "2026-12-18"])
def test_payload_accepts_day_first_argument_and_metric_bullet_aliases(day):
    payload = main.build_retro_story_payload(
        day,
        {
            "metrics_block": "groomed: 2",
            "qualitative_bullets": ["COM-1: great"],
            "went_wrong": "COM-2: flaky",
        },
    )

    assert payload["title"] == "Retro — 2026-12-18"
    assert payload["description"].split("\n\n")[:3] == [
        "## Metrics\n- groomed: 2",
        "## What went well\n- COM-1: great",
        "## What did not go well\n- COM-2: flaky",
    ]


def test_payload_accepts_day_first_without_a_report():
    payload = main.build_retro_story_payload(date(2026, 12, 18), day=None)
    assert payload["title"] == "Retro — 2026-12-18"
    assert payload["description"].startswith("## Metrics\n- no data\n\n")


def test_payload_description_contains_metrics_block_and_qualitative_bullets():
    report = {
        "metrics": {
            "groomed": 4,
            "completed": 3,
            "median_grooming_hours": 2.5,
            "qa_pass": 2,
            "qa_fail": 1,
            "rework": 1,
            "lane_throughput": {"macbook": 2},
            "priority_mix": {"P2": 3},
        },
        "went_well": ["COM-1: shipped cleanly with tests"],
        "went_wrong": ["COM-2: CI failed twice"],
        "action_items": ["COM-2: add missing mock"],
        "shout_outs": ["COM-1: lane macbook"],
    }
    metrics, well, wrong, actions, shouts = main.build_retro_story_payload(report)[
        "description"
    ].split("\n\n")

    assert metrics.startswith("## Metrics\n- completed: 3\n- groomed: 4\n")
    assert "macbook" in metrics
    assert well == "## What went well\n- COM-1: shipped cleanly with tests"
    assert wrong == "## What did not go well\n- COM-2: CI failed twice"
    assert actions == "## Action items\n- COM-2: add missing mock"
    assert shouts == "## Shout-outs\n- COM-1: lane macbook"


def test_payload_description_top_level_metrics_and_no_data_fallback():
    report = {
        "metrics": {},
        "metrics_block": " ",
        "groomed": 2,
        "completed": 0,
        "qualitative_bullets": "COM-1: great",
        "went_wrong": "COM-3: QA failed",
    }
    description = main.build_retro_story_payload(report)["description"]
    assert description.startswith("## Metrics\n- completed: 0\n- groomed: 2\n\n")
    assert "## What went well\n- COM-1: great" in description
    assert "## What did not go well\n- COM-3: QA failed" in description

    empty_day = retro.build_retro_report([], [], [], day="2026-12-18")
    metrics = main.build_retro_story_payload(empty_day)["description"].split("\n\n")[0]
    assert "- completed: 0" in metrics.splitlines()
    assert "- no data" in metrics.splitlines()


def test_payload_without_report_uses_defaults():
    payload = main.build_retro_story_payload()
    assert payload["title"] == f"Retro — {date.today().isoformat()}"
    assert payload["labels"] == ["retro:daily"]
    assert payload["created_at"] == payload["updated_at"]
    assert payload["description"] == main.build_retro_story_payload({})["description"]
    assert payload["description"].split("\n\n") == [
        "## Metrics\n- no data",
        "## What went well\n- no data",
        "## What did not go well\n- no data",
        "## Action items\n- no data",
        "## Shout-outs\n- no data",
    ]


@pytest.mark.parametrize(
    "metrics", ["completed: 2", ["completed: 2", ""], ("completed: 2",)]
)
def test_payload_accepts_metric_bullets_and_nested_qualitative_aliases(metrics):
    report = {
        "metrics": metrics,
        "metrics_block": {"groomed": 2},
        "bullets": ["COM-1 shipped"],
        "qualitative_bullets": "COM-3: fallback",
        "qualitative": {
            "what_went_wrong": "CI failed",
            "try_next": {"COM-2": "add tests"},
        },
        "thanks": ("QA team", None),
    }
    assert main.build_retro_story_payload(report)["description"].split("\n\n") == [
        "## Metrics\n- completed: 2",
        "## What went well\n- COM-1 shipped",
        "## What did not go well\n- CI failed",
        "## Action items\n- COM-2: add tests",
        "## Shout-outs\n- QA team",
    ]
