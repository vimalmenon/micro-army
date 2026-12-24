"""Daily operations digest generation, persistence, and Telegram delivery."""

import logging
from datetime import datetime, timezone

import httpx
from agent_lessons import inject_lessons
from agent_skills import inject_skills
from alert_center import get_alerts
from config import settings
from issue_client import get_backlog
from po import get_focus
from pythia_client import generate_text
from release_notes import get_release_notes
from service_health import check_all_services

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

DIGEST_AGENT_ID = "daily-digest"
TOPICS = ["health", "alerts", "backlog", "releases", "focus"]
SYSTEM = "You are a concise operations assistant writing a morning digest for a homelab admin."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def get_config() -> list[str]:
    """Return configured digest topics, or all topics when no valid config exists."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/digest"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                url,
                params={"id": "config"},
                headers=correlation_headers(),
            )
    except httpx.HTTPError as exc:
        logger.warning("failed to read digest config: %s", exc)
        return TOPICS.copy()

    if response.status_code == 404:
        return TOPICS.copy()
    if response.status_code != 200:
        logger.warning("clio get digest config returned %s", response.status_code)
        return TOPICS.copy()

    topics = (response.json().get("item") or {}).get("topics")
    if not isinstance(topics, list) or not all(
        isinstance(topic, str) and topic in TOPICS for topic in topics
    ):
        return TOPICS.copy()

    return topics


async def set_config(topics: list[str]) -> list[str]:
    """Sanitize and persist digest topics."""
    sanitized = [topic for topic in topics if topic in TOPICS]
    item = {"app": "digest", "id": "config", "topics": sanitized}
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, json=item, headers=correlation_headers())

    if response.status_code != 200:
        logger.warning("clio set digest config returned %s", response.status_code)
        response.raise_for_status()

    return sanitized


async def _collect(topics: list[str]) -> dict[str, str]:
    """Collect compact source data for enabled digest topics."""
    collected: dict[str, str] = {}

    if "health" in topics:
        services = await check_all_services()
        counts = {
            status: sum(1 for service in services if service.status == status)
            for status in ("up", "down", "error")
        }
        problems = [
            f"{service.name} ({service.status})"
            for service in services
            if service.status != "up"
        ]
        collected["health"] = (
            f"up={counts['up']}, down={counts['down']}, error={counts['error']}; "
            f"non-up: {', '.join(problems) if problems else 'none'}"
        )

    if "alerts" in topics:
        alerts = await get_alerts()
        collected["alerts"] = (
            ", ".join(
                f"{alert.get('severity', 'info')} {alert.get('name', '')}"
                for alert in alerts
            )
            or "none"
        )

    if "backlog" in topics:
        # "Todo" is the canonical story state; the vocabulary is defined in story_states.py
        # and mirrored in the admin frontend apps/admin/src/lib/po.ts (STORY_STATE).
        backlog = [item for item in await get_backlog() if item.get("state") == "Todo"][
            :8
        ]
        collected["backlog"] = (
            ", ".join(
                f"{item.get('identifier', '')} {item.get('title', '')}"
                for item in backlog
            )
            or "none"
        )

    if "releases" in topics:
        releases = (await get_release_notes())[:5]
        collected["releases"] = (
            ", ".join(
                f"{release.get('repo', '')}: {release.get('title', '')}"
                for release in releases
            )
            or "none"
        )

    if "focus" in topics:
        focus = await get_focus()
        collected["focus"] = focus or "none"

    return collected


async def generate_digest(topics: list[str]) -> str:
    """Generate a markdown digest from enabled source data."""
    collected = await _collect(topics)
    sections = "\n\n".join(
        f"## {topic}\n{summary}" for topic, summary in collected.items()
    )
    prompt = (
        "Write a concise morning operations digest in markdown. "
        "Use exactly one `## ` section per enabled topic and one summary line per section. "
        "Do not add sections for topics not included below.\n\n"
        f"{sections}"
    )
    system = await inject_lessons(DIGEST_AGENT_ID, SYSTEM)
    system = await inject_skills(DIGEST_AGENT_ID, system)
    return await generate_text(prompt, system)


async def store_digest(text: str) -> dict:
    """Persist the latest generated digest."""
    item = {
        "app": "digest",
        "id": "latest",
        "text": text,
        "created_at": _now(),
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, json=item, headers=correlation_headers())

    if response.status_code != 200:
        logger.warning("clio store digest returned %s", response.status_code)
        response.raise_for_status()

    return response.json().get("item", item)


async def get_latest() -> dict | None:
    """Return the latest stored digest, or None when none exists."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/digest"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url, params={"id": "latest"}, headers=correlation_headers()
        )
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        logger.warning("clio get latest digest returned %s", response.status_code)
        return None
    return response.json().get("item")


async def send_digest(text: str) -> None:
    """Send the digest to Telegram through the notifications service."""
    url = f"{settings.notifications_svc_url.rstrip('/')}/notify"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json={"channel": "telegram", "template": text},
                headers=correlation_headers(),
            )
        if response.status_code != 200:
            logger.warning("notifications send digest returned %s", response.status_code)
    except httpx.HTTPError as exc:
        logger.warning("failed to send digest through notifications service: %s", exc)


async def run_digest() -> dict:
    """Generate, persist, and deliver the daily digest."""
    topics = await get_config()
    text = await generate_digest(topics)

    try:
        await store_digest(text)
    except Exception as exc:  # noqa: BLE001 — delivery must not block the digest
        logger.warning("failed to store daily digest: %s", exc)

    try:
        await send_digest(text)
    except Exception as exc:  # noqa: BLE001 — delivery must not block the digest
        logger.warning("failed to send daily digest: %s", exc)

    return {"digest": text, "topics": topics}
