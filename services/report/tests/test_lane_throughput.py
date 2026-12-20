import inspect

import pytest

from duration_stats import (
    UNASSIGNED_LANE,
    build_lane_throughput,
    compute_lane_throughput,
    lane_throughput,
    lane_throughput_counts,
    throughput_by_lane,
)


def test_empty_input_returns_empty_dict():
    assert build_lane_throughput() == {}
    assert build_lane_throughput([]) == {}


def test_counts_records_per_agent_label():
    records = [
        {"agent_label": "mac3"},
        {"agent_label": "mac2"},
        {"agent_label": "mac3"},
        {"agent": "mac3"},
        {"labels": ["backend", "agent:mac4"]},
        {"labels": ["agent:mac2"]},
    ]
    assert build_lane_throughput(records) == {"mac3": 3, "mac2": 2, "mac4": 1}


def test_missing_or_none_agent_labels_bucket_under_unassigned():
    records = [
        {"agent_label": None},
        {},
        {"agent": None},
        {"labels": []},
        {"labels": None},
        {"agent_label": "   "},
        {"agent_label": "agent:mac3"},
        {"agent": "mac2"},
    ]
    assert build_lane_throughput(records) == {
        UNASSIGNED_LANE: 6,
        "mac3": 1,
        "mac2": 1,
    }


def test_string_records_and_agent_prefix_are_supported():
    assert build_lane_throughput(["mac3", "agent:mac2", " ", None]) == {
        "mac3": 1,
        "mac2": 1,
        UNASSIGNED_LANE: 2,
    }


def test_module_level_aliases_exist_and_annotations_and_docstring_present():
    assert lane_throughput is build_lane_throughput
    assert lane_throughput_counts is build_lane_throughput
    assert throughput_by_lane is build_lane_throughput
    assert compute_lane_throughput is build_lane_throughput
    sig = inspect.signature(build_lane_throughput)
    assert sig.return_annotation is not inspect.Signature.empty
    assert all(
        p.annotation is not inspect.Parameter.empty for p in sig.parameters.values()
    )
    assert build_lane_throughput.__doc__


def test_input_is_not_mutated():
    records = [{"agent_label": "mac3"}, {}]
    snapshot = [dict(item) for item in records]
    build_lane_throughput(records)
    assert records == snapshot
