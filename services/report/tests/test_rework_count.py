"""Tests for the duration_stats rework count helper."""

from __future__ import annotations

import inspect

import duration_stats
from duration_stats import (
    build_rework_count,
    compute_rework_count,
    count_rework,
    rework_count,
    reworked_story_count,
)


def test_empty_input_returns_zero():
    assert build_rework_count([]) == 0
    assert build_rework_count(()) == 0
    assert build_rework_count(records=[]) == 0
    assert build_rework_count() == 0


def test_reopened_story_counts_once():
    records = [
        {"identifier": "COM-1", "reopened": True},
        {"identifier": "COM-2", "is_reopened": True},
        {"identifier": "COM-3", "reopened_flag": "true"},
        {"identifier": "COM-4", "reopen_count": 1},
        {"identifier": "COM-5", "reopens": ["COM-5"]},
    ]
    assert build_rework_count(records) == 5


def test_story_with_more_than_one_qa_cycle_counts_once():
    records = [
        {"story_id": "COM-1", "qa_cycles": ["pass", "fail"]},
        {"story_id": "COM-2", "qa_cycle": 2},
        {"story_id": "COM-3", "qa_verdicts": ["fail", "pass"]},
        {"story_id": "COM-4", "qa_reviews": [{"n": 1}, {"n": 2}]},
        {"story_id": "COM-5", "qa_rounds": ["one", "two"]},
        {"story_id": "COM-6", "qa_cycle_count": 2},
        {"story_id": "COM-7", "qa_pass": 1, "qa_fail": 1},
    ]
    assert build_rework_count(records) == 7


def test_story_with_both_signals_is_counted_once_not_twice():
    records = [
        {"identifier": "COM-1", "reopened": True, "qa_cycles": ["a", "b"]},
        {"identifier": "COM-1", "reopened": True, "qa_cycles": ["a", "b"]},
        {"story_id": "COM-2", "reopened": True, "qa_cycle_count": 3},
    ]
    assert build_rework_count(records) == 2


def test_story_with_neither_condition_is_not_counted():
    records = [
        {"identifier": "COM-1"},
        {"identifier": "COM-2", "reopened": False, "qa_cycles": []},
        {"identifier": "COM-3", "reopened": False, "qa_cycles": ["only one"]},
        {"identifier": "COM-4", "qa_cycle_count": 1},
        {"identifier": "COM-5", "qa_cycles": ["one"], "qa_pass": 1},
        {"identifier": "COM-6", "reopened": "false"},
        "not-a-mapping",
        None,
    ]
    assert build_rework_count(records) == 0


def test_distinct_story_ids_only_and_unresolvable_ids_ignored():
    records = [
        {"id": "COM-1", "reopened": True},
        {"id": "COM-1", "reopened": True},
        {"identifier": "COM-2", "qa_cycle_count": 2},
        {"story_id": "  COM-3  ", "reopened": True},
        {"reopened": True},
        {"identifier": "", "qa_cycle_count": 3},
    ]
    assert build_rework_count(records) == 3
    assert build_rework_count({"identifier": "SOLO", "reopened": True}) == 1
    assert build_rework_count([{"identifier": "INT-1", "reopened": True}]) == 1


def test_helper_is_pure_documented_typed_and_aliased():
    records = [{"identifier": "COM-1", "reopened": True}]
    snapshot = [dict(records[0])]
    result = build_rework_count(records)
    assert isinstance(result, int)
    assert result == 1
    assert records == snapshot
    assert build_rework_count.__doc__
    sig = inspect.signature(build_rework_count)
    assert sig.return_annotation in (int, "int")
    assert rework_count is build_rework_count
    assert compute_rework_count is build_rework_count
    assert count_rework is build_rework_count
    assert reworked_story_count is build_rework_count
    assert duration_stats.build_rework_count is build_rework_count


def test_numeric_ids_numeric_flags_and_container_qa_cycle_counts():
    records = [
        {"id": 42, "reopened": 1},
        {"identifier": "COM-2", "qa_cycle_count": ["one", "two"]},
        {"identifier": "COM-3", "qa_cycle_count": ("one", "two")},
    ]
    assert build_rework_count(records) == 3
