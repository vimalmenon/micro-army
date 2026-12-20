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

from models import NO_DATA_LINE, resolve_report_bullets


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


def _source_texts(value: Any) -> list[str]:
    """Normalize a source (string, mapping, or sequence) into non-empty strings."""
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, Mapping):
        texts: list[str] = []
        for item in value.values():
            texts.extend(_source_texts(item))
        return texts
    if isinstance(value, (list, tuple, set)):
        texts = []
        for item in value:
            texts.extend(_source_texts(item))
        return texts
    return []


def apply_no_data_line(
    bullets: Iterable[Any] | None = None,
    *,
    comment_text: Any = "",
    qa_verdict_text: Any = "",
) -> list[str]:
    """Return a day's bullets, delegating no-data handling to report models.

    ``comment_text`` and ``qa_verdict_text`` are the day's comment and QA
    verdict source text (strings, sequences, or mappings thereof). Delegates to
    :func:`models.resolve_report_bullets`, which returns ``[NO_DATA_LINE]``
    when both sources are empty; otherwise returns the supplied non-empty
    bullets, falling back to the source texts as bullets, so the result is
    never an empty list.
    """
    comment_sources = _source_texts(comment_text)
    qa_sources = _source_texts(qa_verdict_text)
    items = [str(item) for item in (bullets or ()) if str(item).strip()]
    resolved = resolve_report_bullets(
        items,
        comment_text="\n".join(comment_sources) or None,
        qa_verdict_text="\n".join(qa_sources) or None,
    )
    if comment_sources or qa_sources:
        return resolved or [*comment_sources, *qa_sources]
    return resolved


def render_day_bullets(
    day: Mapping[str, Any] | None = None,
    *,
    comments: Any = None,
    qa_verdicts: Any = None,
    bullets: Iterable[Any] | None = None,
) -> list[str]:
    """Render a report day's bullet list using the no-data helper.

    The day may be a mapping with ``comments``/``comment``/``comment_text``,
    ``qa_verdicts``/``qa_verdict``/``qa_verdict_text``, and ``bullets`` fields,
    or the sources may be passed explicitly. Rendering always delegates to
    :func:`apply_no_data_line` (which delegates to
    :func:`models.resolve_report_bullets`) so a day with no comment or QA
    verdict source text emits ``NO_DATA_LINE`` and never an empty bullet list.
    """
    record = day if isinstance(day, Mapping) else {}
    comment_source = (
        comments
        if comments is not None
        else (
            record.get("comments")
            if record.get("comments") is not None
            else (
                record.get("comment_text")
                if record.get("comment_text") is not None
                else record.get("comment")
            )
        )
    )
    qa_source = (
        qa_verdicts
        if qa_verdicts is not None
        else (
            record.get("qa_verdicts")
            if record.get("qa_verdicts") is not None
            else (
                record.get("qa_verdict_text")
                if record.get("qa_verdict_text") is not None
                else record.get("qa_verdict")
            )
        )
    )
    bullet_source = bullets if bullets is not None else (record.get("bullets") or ())
    return apply_no_data_line(
        bullet_source,
        comment_text=comment_source,
        qa_verdict_text=qa_source,
    )


render_day = render_day_bullets


UNASSIGNED_LANE = "unassigned"


def _agent_lane_from_record(record: Any) -> str:
    if isinstance(record, Mapping):
        labels = record.get("labels")
        if isinstance(labels, (list, tuple)):
            for label in labels:
                if isinstance(label, str):
                    normalized = label.strip()
                    if normalized.lower().startswith("agent:"):
                        lane = normalized.split(":", 1)[1].strip()
                        if lane:
                            return lane
        for key in ("agent_label", "agentLabel", "agent", "assigned_agent", "lane"):
            if key in record and record.get(key) is not None:
                value = record[key]
                if isinstance(value, str):
                    normalized = value.strip()
                    if normalized.lower().startswith("agent:"):
                        normalized = normalized.split(":", 1)[1].strip()
                    if normalized:
                        return normalized
                elif value is not None:
                    text = str(value).strip()
                    if text:
                        return text
    elif isinstance(record, str):
        normalized = record.strip()
        if normalized:
            if normalized.lower().startswith("agent:"):
                normalized = normalized.split(":", 1)[1].strip()
            if normalized:
                return normalized
    return UNASSIGNED_LANE


def build_lane_throughput(records: Iterable[Any] = ()) -> dict[str, int]:
    """Count records per agent lane, bucketing missing/None lanes as unassigned."""
    counts: dict[str, int] = {}
    for record in records or ():
        lane = _agent_lane_from_record(record)
        counts[lane] = counts.get(lane, 0) + 1
    return counts


lane_throughput = build_lane_throughput
lane_throughput_counts = build_lane_throughput
throughput_by_lane = build_lane_throughput
compute_lane_throughput = build_lane_throughput
