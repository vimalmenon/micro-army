"""Tests for baseline.py (pure functions)."""

from baseline import flatten_series, summarize


def test_summarize_normal():
    mean, stddev, n = summarize([1.0, 2.0, 3.0])
    assert mean == 2.0
    assert round(stddev, 3) == 0.816
    assert n == 3


def test_summarize_single_sample():
    mean, stddev, n = summarize([5.0])
    assert mean == 5.0
    assert stddev == 0.0
    assert n == 1


def test_summarize_empty():
    assert summarize([]) == (0.0, 0.0, 0)


def test_flatten_series():
    series = [
        {"metric": {}, "values": [[1, "1.5"], [2, "2.5"]]},
        {"metric": {}, "values": [[3, "bad"]]},
    ]
    assert flatten_series(series) == [1.5, 2.5]
