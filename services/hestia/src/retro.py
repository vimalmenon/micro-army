"""Daily retro aggregation and auth guard (scaffold for COM-2242; extended by COM-2237/2238)."""

import hmac
import logging
import os
from datetime import date
from typing import Any, Awaitable, Callable, Iterable

import mnemosyne_client

logger = logging.getLogger(__name__)

RETRO_LABEL = "retro:daily"


class RetroAuthError(PermissionError):
    """Raised when HESTIA_API_KEY is missing or invalid."""


def validate_api_key(api_key: str | None) -> str:
    """Validate a provided HESTIA_API_KEY against os.environ['HESTIA_API_KEY']."""
    expected = os.environ.get("HESTIA_API_KEY")
    if (
        not api_key
        or not expected
        or not hmac.compare_digest(api_key.encode(), expected.encode())
    ):
        raise RetroAuthError("Missing or invalid HESTIA_API_KEY")
    return api_key


def build_retro_report(
    issues: Iterable[Any] = (),
    history: Iterable[Any] = (),
    comments: Iterable[Any] = (),
    day: str | None = None,
    *,
    timestamps: Iterable[Any] = (),
) -> dict[str, Any]:
    """Build a daily retro report (minimal scaffold: emits the explicit 'no data' line)."""
    return {
        "day": day,
        "groomed": 0,
        "completed": 0,
        "no_data": True,
        "line": "no data",
    }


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


def retro_title(day: date) -> str:
    """Return the per-day retrospective story title."""
    return f"Retro — {day.isoformat()}"


def find_daily_retro_story(issues: list[dict], day: date) -> dict | None:
    """Return the existing retro story for day, or None."""
    title = retro_title(day)
    for issue in issues:
        labels = issue.get("labels") or []
        if issue.get("title") == title and RETRO_LABEL in labels:
            return issue
    return None


async def publish_daily_retro(day: date, description: str) -> dict:
    """Create or update the per-day retro story without duplicating it."""
    issues = await mnemosyne_client.get_backlog()
    existing = find_daily_retro_story(issues, day)
    if existing is not None:
        identifier = existing["identifier"]
        await mnemosyne_client.update_issue(identifier, description=description)
        try:
            await mnemosyne_client.add_comment(
                identifier, f"Retro update for {day.isoformat()}"
            )
        except Exception as exc:
            logger.error("retro story comment failed for %s: %s", identifier, exc)
        logger.info("retro story updated for %s: %s", day.isoformat(), identifier)
        return {"action": "updated", "identifier": identifier}

    created = await mnemosyne_client.create_issue(
        retro_title(day), description=description
    )
    identifier = created["identifier"]
    await mnemosyne_client.add_label(identifier, RETRO_LABEL)
    try:
        await mnemosyne_client.add_comment(
            identifier, f"Retro generated for {day.isoformat()}"
        )
    except Exception as exc:
        logger.error("retro story comment failed for %s: %s", identifier, exc)
    logger.info("retro story created for %s: %s", day.isoformat(), identifier)
    return {"action": "created", "identifier": identifier}
