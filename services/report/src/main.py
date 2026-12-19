"""Daily report service handler with fail-soft duration computation."""

from __future__ import annotations

import inspect
import logging
from datetime import date
from typing import Any

from duration_stats import compute_duration_stats
from fastapi import FastAPI
from models import Report

logger = logging.getLogger(__name__)
app = FastAPI(title="Report service")

_DURATION_FIELDS = (
    "median_grooming_duration",
    "mean_grooming_duration",
    "median_cycle_duration",
    "mean_cycle_duration",
)


async def build_report(
    records: list[dict[str, Any]] | None = None,
    day: str | None = None,
) -> Report:
    """Build a daily Report, computing duration stats fail-soft from records.

    Any exception raised while parsing timestamps or computing durations is
    caught broadly, logged with ``logger.error`` and degraded to ``None``
    duration fields so the handler always returns a Report response.
    """
    report_day = day or date.today().isoformat()
    report_records = list(records or [])
    durations: dict[str, float | None] = {field: None for field in _DURATION_FIELDS}
    try:
        stats = compute_duration_stats(records=report_records)
        if inspect.isawaitable(stats):
            stats = await stats
        if not isinstance(stats, dict):
            raise TypeError("duration statistics helper must return a dict")
        durations = {field: stats.get(field) for field in _DURATION_FIELDS}
    except Exception as exc:  # noqa: BLE001 — malformed timestamps must not 500
        logger.error(
            "report duration computation failed for day %s: %s", report_day, exc
        )
        return Report(day=report_day, **durations)

    logger.info("Generated daily report for %s", report_day)
    return Report(day=report_day, **durations)


async def report_handler(
    records: list[dict[str, Any]] | None = None,
    day: str | None = None,
) -> Report:
    """Async report handler returning a Report even on malformed timestamps."""
    return await build_report(records=records, day=day)


get_report = report_handler


@app.get("/report", response_model=Report)
async def get_report_route(day: str | None = None):
    """Return the daily report with fail-soft duration statistics."""
    return await report_handler(day=day)
