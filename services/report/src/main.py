import inspect
import logging
from typing import Any, Iterable

from fastapi import FastAPI

from duration_stats import compute_duration_stats
from models import Report

logger = logging.getLogger(__name__)
app = FastAPI()


def _duration_fields(stats: Any) -> dict[str, Any]:
    return {
        "median_grooming_duration": stats.get("median_grooming_duration"),
        "mean_grooming_duration": stats.get("mean_grooming_duration"),
        "median_cycle_duration": stats.get("median_cycle_duration"),
        "mean_cycle_duration": stats.get("mean_cycle_duration"),
    }


async def build_report(records: Iterable[Any] = ()) -> Report:
    """Build a report with duration fields while preserving non-duration defaults.

    Await the duration statistics helper when it returns an awaitable. If
    computation fails, log the error and return a report without duration stats.
    """
    try:
        stats: Any = compute_duration_stats(records)
        if inspect.isawaitable(stats):
            stats = await stats
    except Exception as exc:
        logger.error(
            "Failed to compute report duration statistics: %s", exc, exc_info=True
        )
        stats = {}

    response = Report(**_duration_fields(stats))
    logger.info("Generated report with duration statistics")
    return response


generate_report = build_report


@app.get("/report", response_model=Report)
async def get_report() -> Report:
    """HTTP handler returning the current report."""
    return await build_report()
