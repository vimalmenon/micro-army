"""Baseline — normal range (mean ± stddev) for a metric series over a lookback window."""

import statistics


def summarize(values: list[float]) -> tuple[float, float, int]:
    """Return (mean, stddev, sample_count). stddev is 0.0 with < 2 samples."""
    if not values:
        return (0.0, 0.0, 0)
    if len(values) < 2:
        return (values[0], 0.0, 1)
    return (statistics.mean(values), statistics.pstdev(values), len(values))


def flatten_series(series: list[dict]) -> list[float]:
    """Flatten a query_range result ([{metric, values:[[ts,'v'],...]}]) to floats."""
    out: list[float] = []
    for s in series:
        for _, v in s.get("values", []):
            try:
                out.append(float(v))
            except (TypeError, ValueError):
                continue
    return out
