"""Pydantic models for the daily report service."""

from typing import Any, Optional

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
