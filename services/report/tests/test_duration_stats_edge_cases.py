from datetime import datetime

import pytest
from duration_stats import compute_duration_stats

T0 = "2026-01-01T00:00:00Z"
T1 = "2026-01-01T01:00:00Z"
T2 = "2026-01-01T02:00:00Z"
T3 = "2026-01-01T03:00:00Z"

NONE_METRICS = {
    "median_grooming_duration": None,
    "mean_grooming_duration": None,
    "median_cycle_duration": None,
    "mean_cycle_duration": None,
}
GROOMING_METRICS = {
    **NONE_METRICS,
    "median_grooming_duration": 7200.0,
    "mean_grooming_duration": 7200.0,
}


def test_none_and_malformed_pairs_are_skipped():
    assert (
        compute_duration_stats(
            grooming_pairs=[
                (None, None),
                ("not-a-date", "still-bad"),
                (T0, None),
                (None, T1),
                (T0, "2026-01-01T01:00:00"),
                ("too-short",),
                "not-a-pair",
            ]
        )
        == NONE_METRICS
    )


def test_malformed_pairs_mixed_with_valid_samples():
    result = compute_duration_stats(
        grooming_pairs=[(None, None), ("bad", "bad"), (T0, T1), (T0, T3)]
    )

    assert result == GROOMING_METRICS


def test_non_string_and_datetime_endpoints():
    start = datetime(2026, 1, 1)
    result = compute_duration_stats(
        grooming_pairs=[
            (start, start.replace(hour=1)),
            (123, 456),
            (start, None),
            (start, start.replace(hour=3)),
        ],
        cycle_pairs=[("too-short",), (None, None), ("bad", T1)],
    )

    assert result == GROOMING_METRICS


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param(
            {"grooming_pairs": [(T0, T1)], "cycle_pairs": [(T0, T2)]},
            id="explicit-pairs",
        ),
        pytest.param(
            {
                "records": [
                    {
                        "grooming_started_at": T0,
                        "grooming_completed_at": T1,
                        "started_at": T0,
                        "completed_at": T2,
                    }
                ]
            },
            id="one-record",
        ),
    ],
)
def test_single_sample_returns_none_metrics(kwargs):
    assert compute_duration_stats(**kwargs) == NONE_METRICS


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"records": ()}, id="records-tuple"),
        pytest.param({"records": []}, id="records-list"),
        pytest.param({"grooming_pairs": []}, id="grooming-pairs"),
        pytest.param({"cycle_pairs": []}, id="cycle-pairs"),
        pytest.param(
            {"records": [], "grooming_pairs": [], "cycle_pairs": []},
            id="all-empty",
        ),
    ],
)
def test_empty_iterables_return_none_metrics(kwargs):
    assert compute_duration_stats(**kwargs) == NONE_METRICS


def test_none_records_returns_none_metrics():
    assert compute_duration_stats(None) == NONE_METRICS


def test_non_dict_records_are_skipped():
    records = [
        "not a dict",
        42,
        None,
        ["started_at", "completed_at"],
        {"unrelated": "value"},
    ]

    assert compute_duration_stats(records) == NONE_METRICS


def test_non_dict_records_mixed_with_valid_mappings():
    records = [
        "junk",
        None,
        7,
        {
            "grooming_started_at": T0,
            "grooming_completed_at": T1,
            "started_at": T0,
            "completed_at": T3,
        },
        {
            "grooming_started_at": "bad",
            "grooming_completed_at": T1,
            "started_at": T0,
            "completed_at": "bad",
        },
        {
            "grooming_started_at": T0,
            "grooming_completed_at": T3,
            "started_at": T0,
            "completed_at": T1,
        },
        [("x", "y")],
    ]

    result = compute_duration_stats(records)

    assert result == {
        **GROOMING_METRICS,
        "median_cycle_duration": 7200.0,
        "mean_cycle_duration": 7200.0,
    }
    assert all(isinstance(value, float) for value in result.values())
