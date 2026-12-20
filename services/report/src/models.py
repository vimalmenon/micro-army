"""Pydantic models for the daily report service."""

from typing import Any, Iterable, Optional

from pydantic import BaseModel, Field


class Report(BaseModel):
    """Daily report payload, backward-compatible with optional duration metrics."""

    day: Optional[str] = None
    groomed: int = 0
    completed: int = 0
    no_data: bool = False
    line: str = ""
    metrics: dict[str, Any] = Field(default_factory=dict)
    bullets: list[Any] = Field(default_factory=list)
    qa_pass: int = 0
    qa_fail: int = 0
    qa_results: list[dict[str, Any]] = Field(default_factory=list)
    median_grooming_duration: Optional[float] = None
    mean_grooming_duration: Optional[float] = None
    median_cycle_duration: Optional[float] = None
    mean_cycle_duration: Optional[float] = None
    rework_count: int = 0
    lane_throughput: dict[str, int] = Field(default_factory=dict)
    priority_mix: dict[str, int] = Field(default_factory=dict)


ReportModel = Report
DailyReport = Report
RetroReport = Report


NO_DATA_LINE = "no data"
NO_DATA_LINE_TEXT = NO_DATA_LINE
EXPLICIT_NO_DATA_LINE = NO_DATA_LINE
REPORT_NO_DATA_LINE = NO_DATA_LINE


def _normalize_story_id(value: Any) -> str | None:
    """Return a non-empty story id string, or None when unresolvable."""
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _bullet_text(value: Any) -> str | None:
    """Return a bullet's verbatim text, or None when it has no usable text."""
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, dict):
        for key in ("text", "body", "bullet", "line"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate
    return None


def attach_story_id(
    bullets: Iterable[Any] | None = None, story_id: Any = None
) -> list[dict[str, str]]:
    """Attach ``story_id`` to each bullet, excluding bullets without an id.

    Returns a list of ``{"story_id": <non-empty str>, "text": <verbatim str>}``
    mappings. Bullets with no text are skipped, and when ``story_id`` cannot be
    resolved to a non-empty id every bullet is excluded (never emitted with a
    null/blank id).
    """
    normalized = _normalize_story_id(story_id)
    if normalized is None:
        return []
    attached: list[dict[str, str]] = []
    for bullet in bullets or ():
        text = _bullet_text(bullet)
        if text is None:
            continue
        attached.append({"story_id": normalized, "text": text})
    return attached


def extract_bullets_with_story_ids(records: Iterable[Any] = ()) -> list[dict[str, str]]:
    """Extract bullets from story records and attach each record's story id.

    Each record may be a mapping carrying a resolvable story id under
    ``story_id``, ``identifier``, ``issue_id``, or ``id`` plus bullets under
    ``bullets`` (list of strings/dicts, or a single string), or a
    ``(story_id, bullet)`` 2-tuple. A bullet mapping may carry its own
    ``story_id``/``identifier``/``issue_id``/``text``/``body``/``bullet``/
    ``line``. Records/bullets without a non-empty story id are excluded.
    """
    source_records: Iterable[Any]
    if isinstance(records, dict):
        source_records = [records]
    else:
        source_records = records or ()

    extracted: list[dict[str, str]] = []
    for record in source_records:
        if isinstance(record, dict):
            record_id = None
            for key in ("story_id", "identifier", "issue_id", "id"):
                candidate = _normalize_story_id(record.get(key))
                if candidate is not None:
                    record_id = candidate
                    break
            raw_bullets: Any = record.get("bullets")
            if raw_bullets is None:
                for key in ("items", "lines", "text", "body"):
                    if record.get(key) is not None:
                        raw_bullets = record.get(key)
                        break
            if isinstance(raw_bullets, str):
                raw_bullets = [raw_bullets]
            if not isinstance(raw_bullets, (list, tuple)):
                raw_bullets = []
            for bullet in raw_bullets:
                bullet_id = record_id
                if isinstance(bullet, dict):
                    for key in ("story_id", "identifier", "issue_id"):
                        candidate = _normalize_story_id(bullet.get(key))
                        if candidate is not None:
                            bullet_id = candidate
                            break
                extracted.extend(attach_story_id([bullet], bullet_id))
        elif isinstance(record, (list, tuple)) and len(record) == 2:
            extracted.extend(attach_story_id([record[1]], record[0]))
    return extracted


attach_story_ids = extract_bullets_with_story_ids


def resolve_report_bullets(
    bullets: Iterable[str] | None = None,
    comment_text: str | None = None,
    qa_verdict_text: str | None = None,
    *,
    comment: str | None = None,
    qa_verdict: str | None = None,
    story_id: Any = None,
) -> list[Any]:
    """Return bullets, or the explicit no-data line when both sources are empty.

    When ``story_id`` is omitted, behavior is unchanged (list of bullet
    strings). When supplied, each resolved bullet is returned as a
    ``{"story_id", "text"}`` mapping via :func:`attach_story_id`, and bullets
    with no resolvable non-empty story id are excluded.
    """
    if comment_text is None:
        comment_text = comment
    if qa_verdict_text is None:
        qa_verdict_text = qa_verdict
    has_comment = isinstance(comment_text, str) and bool(comment_text.strip())
    has_verdict = isinstance(qa_verdict_text, str) and bool(qa_verdict_text.strip())
    resolved: list[Any]
    if not has_comment and not has_verdict:
        resolved = [NO_DATA_LINE]
    elif bullets is None:
        resolved = []
    elif isinstance(bullets, list):
        resolved = bullets
    else:
        resolved = list(bullets)
    if story_id is None:
        return resolved
    return attach_story_id(resolved, story_id)


resolve_bullets = resolve_report_bullets
report_bullets = resolve_report_bullets
day_bullets = resolve_report_bullets
render_report_bullets = resolve_report_bullets
display_bullets = resolve_report_bullets
ensure_no_data_line = resolve_report_bullets
with_no_data_line = resolve_report_bullets
bullets_or_no_data_line = resolve_report_bullets
no_data_line_for_bullets = resolve_report_bullets
bullets_with_story_ids = resolve_report_bullets
