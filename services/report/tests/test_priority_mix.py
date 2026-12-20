import inspect

import pytest

from duration_stats import (
    build_priority_distribution,
    build_priority_mix,
    compute_priority_mix,
    priority_mix,
    priority_mix_counts,
)


def test_empty_input_returns_empty_dict():
    assert build_priority_mix() == {}
    assert build_priority_mix([]) == {}


def test_counts_each_records_priority_value():
    records = [
        {"priority": "P1"},
        {"priority": "P2"},
        {"priority": "p1"},
        {"priority": 2},
        {"priority": 1},
        {"priority": 0},
        {"priority": "P4"},
    ]
    assert build_priority_mix(records) == {
        "P0": 1,
        "P1": 3,
        "P2": 2,
        "P4": 1,
    }


def test_numeric_strings_normalize_and_missing_or_blank_are_skipped():
    records = [
        {"priority": "2"},
        {"priority": " 3 "},
        {"priority": None},
        {"priority": "   "},
        {},
        "P1",
    ]
    assert build_priority_mix(records) == {"P1": 1, "P2": 1, "P3": 1}


def test_unknown_priority_values_are_counted_without_mutating_input():
    records = [{"priority": "high"}, {"priority": "HIGH"}]
    snapshot = [dict(record) for record in records]
    assert build_priority_mix(records) == {"high": 1, "HIGH": 1}
    assert records == snapshot


def test_module_aliases_annotations_and_docstring():
    assert priority_mix is build_priority_mix
    assert priority_mix_counts is build_priority_mix
    assert compute_priority_mix is build_priority_mix
    assert build_priority_distribution is build_priority_mix
    sig = inspect.signature(build_priority_mix)
    assert sig.return_annotation is not inspect.Signature.empty
    assert all(
        p.annotation is not inspect.Parameter.empty for p in sig.parameters.values()
    )
    assert build_priority_mix.__doc__


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("P0", "P0"),
        ("p4", "P4"),
        ("2", "P2"),
        (3, "P3"),
        ("  p1 ", "P1"),
    ],
)
def test_priority_label_forms(value, expected):
    assert build_priority_mix([{"priority": value}]) == {expected: 1}
