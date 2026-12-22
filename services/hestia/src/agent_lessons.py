"""Clio-backed lessons and bounded prompt context for Hestia agents."""

import asyncio
import logging
from datetime import datetime, timezone
from json import JSONDecodeError
from uuid import uuid4

import httpx
from athena_client import UpstreamError
from clio_client import get_item_strict as get_item
from clio_client import put_item

AGENT_LESSONS_APP = "agent-lessons"
DEFAULT_LIMIT = 5
MAX_LESSONS = 20
MAX_LESSON_CHARS = 500
MAX_PROMPT_CHARS = 2000
LESSONS_HEADING = "Lessons learned from prior outcomes:"
STATUS_ACTIVE = "active"
STATUS_RETIRED = "retired"
PROMPT_LOOKUP_TIMEOUT = 0.5

logger = logging.getLogger(__name__)


class AgentLessonNotFoundError(ValueError):
    """The requested lesson does not exist for this agent."""


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_agent_id(agent_id: str) -> str:
    key = _strip(agent_id)
    if not key:
        raise ValueError("agent_id is required")
    return key


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_provenance(
    source_outcome_id: object, evidence: object, provenance: object
) -> dict[str, str]:
    nested = provenance if isinstance(provenance, dict) else {"evidence": provenance}
    return {
        "source_outcome_id": _strip(source_outcome_id)
        or _strip(nested.get("source_outcome_id")),
        "evidence": _strip(evidence) or _strip(nested.get("evidence")),
    }


def _coerce_hit_count(value: object) -> int:
    # Clio serializes DynamoDB Decimal values as strings.
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        try:
            return max(0, int(value))
        except ValueError:
            pass
    return 0


def _coerce_lessons(doc: object, agent_id: str) -> list[dict]:
    entries = doc.get("lessons") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        return []

    lessons = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        lesson_id, text = _strip(entry.get("id")), _strip(entry.get("text"))
        if not lesson_id or not text:
            continue
        provenance = _normalize_provenance(
            entry.get("source_outcome_id"),
            entry.get("evidence"),
            entry.get("provenance"),
        )
        lessons.append(
            {
                **entry,
                "id": lesson_id,
                "agent_id": agent_id,
                "text": text,
                **provenance,
                "provenance": provenance,
                "created_at": _strip(entry.get("created_at")),
                "hit_count": _coerce_hit_count(entry.get("hit_count")),
                "status": (
                    STATUS_RETIRED
                    if entry.get("status") == STATUS_RETIRED
                    else STATUS_ACTIVE
                ),
                "retired_at": _strip(entry.get("retired_at")) or None,
            }
        )
    return lessons


async def _read_lessons(key: str) -> list[dict]:
    # A failed read must not look like a missing document before a write.
    return _coerce_lessons(await get_item(AGENT_LESSONS_APP, key), key)


async def _save_lessons(key: str, lessons: list[dict], now: str) -> None:
    # shortcut: whole-document writes can race; use conditional updates for concurrent writers.
    try:
        await put_item(
            AGENT_LESSONS_APP, key, agent_id=key, lessons=lessons, updated_at=now
        )
    except (httpx.HTTPError, JSONDecodeError) as exc:
        raise UpstreamError("Clio failed to save agent lessons") from exc


async def add_lesson(
    agent_id: str,
    text: str,
    *,
    source_outcome_id: str = "",
    evidence: str = "",
    provenance: dict[str, str] | str | None = None,
) -> dict:
    key = _normalize_agent_id(agent_id)
    text = _strip(text)
    if not text:
        raise ValueError("lesson text is required")
    provenance = _normalize_provenance(source_outcome_id, evidence, provenance)
    if not any(provenance.values()):
        raise ValueError("provenance is required (source_outcome_id or evidence)")

    lessons = await _read_lessons(key)
    now = _now()
    lesson = {
        "id": uuid4().hex[:12],
        "agent_id": key,
        "text": text,
        **provenance,
        "provenance": provenance,
        "created_at": now,
        "hit_count": 0,
        "status": STATUS_ACTIVE,
        "retired_at": None,
    }
    lessons.append(lesson)
    await _save_lessons(key, lessons, now)
    return lesson


async def list_lessons(agent_id: str, status: str | None = None) -> list[dict]:
    key = _normalize_agent_id(agent_id)
    if status not in (None, STATUS_ACTIVE, STATUS_RETIRED):
        raise ValueError("invalid lesson status")
    lessons = await _read_lessons(key)
    return sorted(
        (lesson for lesson in lessons if status is None or lesson["status"] == status),
        key=lambda lesson: lesson["created_at"],
        reverse=True,
    )


async def retire_lesson(agent_id: str, lesson_id: str) -> dict:
    key = _normalize_agent_id(agent_id)
    lesson_id = _strip(lesson_id)
    if not lesson_id:
        raise ValueError("lesson_id is required")
    lessons = await _read_lessons(key)
    for lesson in lessons:
        if lesson["id"] == lesson_id:
            if lesson["status"] != STATUS_RETIRED:
                now = _now()
                lesson.update(status=STATUS_RETIRED, retired_at=now)
                await _save_lessons(key, lessons, now)
            return lesson
    raise AgentLessonNotFoundError(f"lesson {lesson_id} not found")


def _prompt_line(text: str) -> str:
    return "- " + " ".join(text.splitlines())


def _bounded_lessons(lessons: list[dict], limit: int) -> list[dict]:
    selected = []
    size = len(LESSONS_HEADING)
    for lesson in lessons[:limit]:
        text = lesson["text"]
        if len(text) > MAX_LESSON_CHARS:
            text = text[: MAX_LESSON_CHARS - 1] + "…"
        size += len("\n- ") + len(text)
        if size > MAX_PROMPT_CHARS:
            break
        selected.append({**lesson, "text": text})
    return selected


async def lessons_for_agent(
    agent_id: str, limit: int | None = DEFAULT_LIMIT
) -> list[dict]:
    key = _normalize_agent_id(agent_id)
    if limit is None:
        limit = DEFAULT_LIMIT
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise ValueError("limit must be an integer")
    if limit <= 0:
        return []
    try:
        lessons = await _read_lessons(key)
    except UpstreamError as exc:
        logger.warning("Could not load lessons for %s: %s", key, exc)
        return []
    active = sorted(
        (lesson for lesson in lessons if lesson["status"] == STATUS_ACTIVE),
        key=lambda lesson: (lesson["hit_count"], lesson["created_at"]),
        reverse=True,
    )
    return _bounded_lessons(active, min(limit, MAX_LESSONS))


def format_lessons_block(lessons: list[dict]) -> str:
    selected = _bounded_lessons(lessons, MAX_LESSONS)
    if not selected:
        return ""
    return "\n".join(
        [LESSONS_HEADING, *(_prompt_line(lesson["text"]) for lesson in selected)]
    )


def apply_lessons(system_prompt: str, lessons: list[dict]) -> str:
    block = format_lessons_block(lessons)
    if not block:
        return system_prompt
    return f"{system_prompt.rstrip()}\n\n{block}" if system_prompt.strip() else block


async def inject_lessons(
    agent_id: str, system_prompt: str = "", *, limit: int | None = None
) -> str:
    try:
        lessons = await asyncio.wait_for(
            lessons_for_agent(agent_id, DEFAULT_LIMIT if limit is None else limit),
            timeout=PROMPT_LOOKUP_TIMEOUT,
        )
        return apply_lessons(system_prompt, lessons)
    except Exception as exc:
        logger.warning("Could not inject lessons for %s: %r", agent_id, exc)
        return system_prompt


inject_agent_lessons = inject_lessons
