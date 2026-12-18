"""Daily retro aggregation and auth guard (scaffold for COM-2242; extended by COM-2237/2238)."""

import hmac
import os
from typing import Any, Awaitable, Callable, Iterable


class RetroAuthError(PermissionError):
    """Raised when HESTIA_API_KEY is missing or invalid."""


def validate_api_key(api_key: str | None) -> str:
    """Validate a provided HESTIA_API_KEY against os.environ['HESTIA_API_KEY']."""
    expected = os.environ.get("HESTIA_API_KEY")
    if not api_key or not expected or not hmac.compare_digest(api_key.encode(), expected.encode()):
        raise RetroAuthError("Missing or invalid HESTIA_API_KEY")
    return api_key


def build_retro_report(
    issues: Iterable[Any] = (),
    history: Iterable[Any] = (),
    comments: Iterable[Any] = (),
    day: str | None = None,
) -> dict[str, Any]:
    """Build a daily retro report (minimal scaffold: emits the explicit 'no data' line)."""
    return {"day": day, "groomed": 0, "completed": 0, "no_data": True, "line": "no data"}


async def run_retro_daily(
    *,
    api_key: str | None = None,
    day: str | None = None,
    fetch_issues: Callable[[], Awaitable[list[Any]]] | None = None,
    fetch_history: Callable[[], Awaitable[list[Any]]] | None = None,
    fetch_comments: Callable[[], Awaitable[list[Any]]] | None = None,
) -> dict[str, Any]:
    """Entry point for the daily retro flow: validates HESTIA_API_KEY before any fetch."""
    validate_api_key(api_key)
    issues = await fetch_issues() if fetch_issues is not None else []
    history = await fetch_history() if fetch_history is not None else []
    comments = await fetch_comments() if fetch_comments is not None else []
    return build_retro_report(issues, history, comments, day)
