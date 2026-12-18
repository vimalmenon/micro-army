"""Daily retrospective story publishing (idempotent per day)."""

import logging
from datetime import date

import mnemosyne_client

logger = logging.getLogger(__name__)

RETRO_LABEL = "retro:daily"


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
        await mnemosyne_client.add_comment(
            identifier, f"Retro update for {day.isoformat()}"
        )
        logger.info("retro story updated for %s: %s", day.isoformat(), identifier)
        return {"action": "updated", "identifier": identifier}

    created = await mnemosyne_client.create_issue(
        retro_title(day), description=description
    )
    identifier = created["identifier"]
    await mnemosyne_client.add_label(identifier, RETRO_LABEL)
    await mnemosyne_client.add_comment(
        identifier, f"Retro generated for {day.isoformat()}"
    )
    logger.info("retro story created for %s: %s", day.isoformat(), identifier)
    return {"action": "created", "identifier": identifier}
