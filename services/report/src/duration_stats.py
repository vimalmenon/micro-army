"""Pure duration statistics helper for daily report metrics.

Contract
--------
``compute_duration_stats(records=(), *, grooming_pairs=None, cycle_pairs=None)``
returns a dict with float-or-None seconds values:

- ``median_grooming_duration`` / ``mean_grooming_duration``
- ``median_cycle_duration`` / ``mean_cycle_duration``

It accepts mapping records with ISO ``grooming_started_at`` /
``grooming_completed_at`` and ``started_at`` / ``completed_at`` fields, or
explicit ``(start, end)`` pair iterables. Missing or unparseable endpoints
are skipped; malformed input is fail-soft (None values, never raises), and
empty or single-sample sets return None for that metric.
"""

import statistics
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional


def _parse_iso(value: Any) -> Optional[datetime]:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value
    return None


def _duration_seconds(start: Any, end: Any) -> Optional[float]:
    started = _parse_iso(start)
    completed = _parse_iso(end)
    if started is None or completed is None:
        return None
    try:
        return (completed - started).total_seconds()
    except TypeError:
        return None


def _median_mean(values: list[float]) -> tuple[Optional[float], Optional[float]]:
    if len(values) < 2:
        return None, None
    try:
        return float(statistics.median(values)), float(statistics.mean(values))
    except (TypeError, ValueError, statistics.StatisticsError):
        return None, None


def compute_duration_stats(
    records: Iterable[Any] = (),
    *,
    grooming_pairs: Optional[Iterable[tuple[Any, Any]]] = None,
    cycle_pairs: Optional[Iterable[tuple[Any, Any]]] = None,
) -> dict[str, Optional[float]]:
    """Return median/mean grooming and cycle durations in seconds, fail-soft.

    Returns a dict with keys ``median_grooming_duration``,
    ``mean_grooming_duration``, ``median_cycle_duration`` and
    ``mean_cycle_duration``. Malformed or missing timestamps yield None
    values without raising; empty/single-sample sets yield None.
    """
    grooming_values: list[float] = []
    cycle_values: list[float] = []

    if grooming_pairs is not None:
        for pair in grooming_pairs:
            if isinstance(pair, (tuple, list)) and len(pair) == 2:
                duration = _duration_seconds(pair[0], pair[1])
                if duration is not None:
                    grooming_values.append(duration)
    if cycle_pairs is not None:
        for pair in cycle_pairs:
            if isinstance(pair, (tuple, list)) and len(pair) == 2:
                duration = _duration_seconds(pair[0], pair[1])
                if duration is not None:
                    cycle_values.append(duration)

    if grooming_pairs is None and cycle_pairs is None:
        for record in records or ():
            if not isinstance(record, Mapping):
                continue
            duration = _duration_seconds(
                record.get("grooming_started_at"), record.get("grooming_completed_at")
            )
            if duration is not None:
                grooming_values.append(duration)
            duration = _duration_seconds(
                record.get("started_at"), record.get("completed_at")
            )
            if duration is not None:
                cycle_values.append(duration)

    grooming_median, grooming_mean = _median_mean(grooming_values)
    cycle_median, cycle_mean = _median_mean(cycle_values)
    return {
        "median_grooming_duration": grooming_median,
        "mean_grooming_duration": grooming_mean,
        "median_cycle_duration": cycle_median,
        "mean_cycle_duration": cycle_mean,
    }


duration_statistics = compute_duration_stats
duration_stats = compute_duration_stats
