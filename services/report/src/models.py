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
    bullets: list[str] = Field(default_factory=list)
    qa_pass: int = 0
    qa_fail: int = 0
    qa_results: list[dict[str, Any]] = Field(default_factory=list)
    median_grooming_duration: Optional[float] = None
    mean_grooming_duration: Optional[float] = None
    median_cycle_duration: Optional[float] = None
    mean_cycle_duration: Optional[float] = None


ReportModel = Report
DailyReport = Report
RetroReport = Report


NO_DATA_LINE = "no data"
NO_DATA_LINE_TEXT = NO_DATA_LINE
EXPLICIT_NO_DATA_LINE = NO_DATA_LINE
REPORT_NO_DATA_LINE = NO_DATA_LINE


def resolve_report_bullets(
    bullets: Iterable[str] | None = None,
    comment_text: str | None = None,
    qa_verdict_text: str | None = None,
    *,
    comment: str | None = None,
    qa_verdict: str | None = None,
) -> list[str]:
    """Return bullets, or the explicit no-data line when both sources are empty."""
    if comment_text is None:
        comment_text = comment
    if qa_verdict_text is None:
        qa_verdict_text = qa_verdict
    has_comment = isinstance(comment_text, str) and bool(comment_text.strip())
    has_verdict = isinstance(qa_verdict_text, str) and bool(qa_verdict_text.strip())
    if not has_comment and not has_verdict:
        return [NO_DATA_LINE]
    if bullets is None:
        return []
    if isinstance(bullets, list):
        return bullets
    return list(bullets)


resolve_bullets = resolve_report_bullets
report_bullets = resolve_report_bullets
day_bullets = resolve_report_bullets
render_report_bullets = resolve_report_bullets
display_bullets = resolve_report_bullets
ensure_no_data_line = resolve_report_bullets
with_no_data_line = resolve_report_bullets
bullets_or_no_data_line = resolve_report_bullets
no_data_line_for_bullets = resolve_report_bullets
