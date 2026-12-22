from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timezone

import po_status
import scope_profiles
from agent_lessons import UX_MAX_LESSONS_PER_SCOPE, inject_active_lessons
from clio_client import put_item
from fail_soft import fail_soft_call
from issue_client import get_backlog
from po import suggest_next
from pythia_client import generate_text
from story_states import TERMINAL_STATES as _TERMINAL_STATES

logger = logging.getLogger(__name__)

MAX_OPEN_UX_STORIES = 3
UX_AGENT_ID = "ux-designer"
DECISION_APP = "ux-story-generator"
DEFAULT_PRIORITY = 3
UX_PREFIX = "UX:"
_UX_WORD_RE = re.compile(r"\bux\b", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_ux_story(item: dict) -> bool:
    title = item.get("title", "")
    labels = item.get("labels", [])
    return bool(
        _UX_WORD_RE.search(title)
        or any(str(label).casefold() == "ux" for label in labels)
    )


def _has_ux_prefix(title: str) -> bool:
    return title.strip().upper().startswith(UX_PREFIX)


def open_ux_stories(backlog: list[dict]) -> list[dict]:
    """Return open stories with the generator's title prefix."""
    return [
        item
        for item in backlog
        if _has_ux_prefix(item.get("title", ""))
        and item.get("state") not in _TERMINAL_STATES
    ]


def ensure_ux_prefix(title: str) -> str:
    if not title.strip() or _UX_WORD_RE.search(title):
        return title
    return f"{UX_PREFIX} {title}"


def parse_candidate(text: str) -> dict | None:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().lower() in {"```", "```json"}:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        candidate = json.loads(text)
    except json.JSONDecodeError:
        return None

    if not isinstance(candidate, dict):
        return None

    title = str(candidate.get("title", "")).strip()
    if not title:
        return None

    description = candidate.get("description", "")
    description = description.strip() if isinstance(description, str) else ""

    priority = candidate.get("priority", DEFAULT_PRIORITY)
    if not isinstance(priority, int):
        priority = DEFAULT_PRIORITY

    return {
        "title": title,
        "description": description,
        "priority": priority,
    }


async def generate_ux_candidate(
    recommendation: str,
    oracle_focus: str,
    backlog: list[dict],
    profile: str | None = None,
) -> dict | None:
    existing_titles = [item.get("title", "") for item in backlog[:120]]
    prompt = f"""
You are a UX designer identifying one genuinely useful UX improvement.

PO recommendation:
{recommendation}

Oracle focus:
{oracle_focus}

Existing story titles (do NOT duplicate):
{json.dumps(existing_titles)}

Return ONLY a JSON object in this exact shape:
{{"title": "...", "description": "...", "priority": 3}}

The title should start with "{UX_PREFIX}".
Priority must be 2=High, 3=Medium, or 4=Low.
If no genuinely new improvement is warranted, return:
{{"title": "", "description": "", "priority": 3}}
""".strip()

    if profile is None:
        system = await inject_active_lessons(UX_AGENT_ID)
    else:
        system = await inject_active_lessons(
            UX_AGENT_ID,
            profile_id=profile,
            limit=UX_MAX_LESSONS_PER_SCOPE * 3,
            max_per_scope=UX_MAX_LESSONS_PER_SCOPE,
        )
    raw = (
        await generate_text(prompt, system=system)
        if system
        else await generate_text(prompt)
    )
    candidate = parse_candidate(raw)
    if candidate is not None:
        candidate["title"] = ensure_ux_prefix(candidate["title"])
    return candidate


async def _record_decision(reason: str, *, suggestion_id: str | None = None) -> dict:
    decision = {"created_identifier": None, "reason": reason}
    if suggestion_id is not None:
        decision["suggestion_id"] = suggestion_id
    try:
        await put_item(
            DECISION_APP,
            f"run-{uuid.uuid4().hex[:12]}",
            created_at=_now_iso(),
            **decision,
        )
    except Exception:
        logger.warning("failed to record UX story generator decision", exc_info=True)

    logger.info("UX story generator: %s", reason)
    return decision


async def run_ux_story_generation() -> dict:
    backlog = await get_backlog()

    open_stories = open_ux_stories(backlog)
    open_count = len(open_stories)
    if open_count >= MAX_OPEN_UX_STORIES:
        ids = [item["identifier"] for item in open_stories if item.get("identifier")]
        suffix = f" ({', '.join(ids)})" if len(ids) == open_count else ""
        return await _record_decision(
            reason=(
                f"cap: {open_count} open UX stories already at cap of "
                f"{MAX_OPEN_UX_STORIES}{suffix}"
            )
        )

    try:
        suggestion = await suggest_next(limit=1)
    except Exception as exc:
        return await _record_decision(reason=f"PO consultation failed: {exc}")

    try:
        profile = await scope_profiles.get_active_story_profile()
        candidate = await generate_ux_candidate(
            suggestion.get("recommendation", ""),
            suggestion.get("oracle_focus", ""),
            backlog,
            profile=profile,
        )
    except Exception as exc:
        return await _record_decision(reason=f"generation failed: {exc}")

    if not candidate:
        return await _record_decision(reason="suppress: no new UX improvement proposed")

    if po_status.is_duplicate_title(candidate["title"], backlog):
        return await _record_decision(
            reason=f"dedupe: '{candidate['title']}' overlaps an existing story"
        )

    open_suggestions = await fail_soft_call(
        po_status.list_suggestions,
        status=po_status.STATUS_OPEN,
        default=[],
        logger=logger,
        message="could not load open UX suggestions for dedupe",
        level=logging.WARNING,
    )
    if po_status.is_duplicate_title(candidate["title"], open_suggestions):
        return await _record_decision(
            reason=f"dedupe: '{candidate['title']}' overlaps an open suggestion"
        )

    try:
        priority = candidate["priority"]
        stored = await po_status.create_ux_suggestion(
            candidate["title"],
            candidate["description"],
            profile=profile,
            screen="",
            viewport="",
            severity={1: "high", 2: "high", 3: "medium", 4: "low"}.get(
                priority, "medium"
            ),
            evidence_screenshot_ids=[],
            priority=priority,
            source="UX Designer",
        )
        suggestion_id = stored["id"]
    except Exception as exc:
        return await _record_decision(reason=f"store failed: {exc}")

    return await _record_decision(
        reason=f"suggested: {suggestion_id}", suggestion_id=suggestion_id
    )
