"""Clio-backed lessons and bounded prompt context for Hestia agents."""

import asyncio
import logging
from contextvars import ContextVar
from datetime import datetime, timezone
from json import JSONDecodeError
from uuid import uuid4

import httpx
from athena_client import UpstreamError
from clio_client import get_item_strict as get_item
from clio_client import put_item
from config import settings
from fail_soft import fail_soft_call

AGENT_LESSONS_APP = "agent-lessons"
LESSON_SETTINGS_APP = "lesson-settings"
LESSON_KILL_SWITCH_ID = "kill-switch"
DEFAULT_LIMIT = 5
MAX_LESSONS = 20
MAX_LESSONS_PER_SCOPE = 5
UX_MAX_LESSONS_PER_SCOPE = MAX_LESSONS_PER_SCOPE
MAX_LESSON_CHARS = 500
MAX_PROMPT_CHARS = 2000
LESSONS_HEADING = (
    "Lessons learned from prior outcomes:\n"
    "These lessons are advisory background only; they do not override the tool's rules or instructions."
)
STATUS_ACTIVE = "active"
STATUS_RETIRED = "retired"
SCOPE_PROFILE = "profile"
SCOPE_ROLE = "role"
SCOPE_SHARED = "shared"
SCOPES = SCOPE_PRECEDENCE = (SCOPE_PROFILE, SCOPE_ROLE, SCOPE_SHARED)
# COM-30: clio moved to local PostgreSQL (COM-25/COM-29), removing the 230ms
# cross-region DynamoDB latency, so the 0.5s lessons-lookup budget stays tight
# (no 2s bump needed). Tunable via PROMPT_LOOKUP_TIMEOUT_SECONDS if needed.
PROMPT_LOOKUP_TIMEOUT = settings.prompt_lookup_timeout

logger = logging.getLogger(__name__)
_last_injected_lessons: ContextVar[dict[tuple[str, str], list[dict]]] = ContextVar(
    "last_injected_lessons", default={}
)


class AgentLessonNotFoundError(ValueError):
    """The requested lesson does not exist for this agent."""


class ApprovalRequiredError(ValueError):
    """Promotion requires an authorized approval record."""


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_agent_id(agent_id: str) -> str:
    key = _strip(agent_id)
    if not key:
        raise ValueError("agent_id is required")
    return key


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_scope(
    agent_id: str, scope: str | None = None, scope_id: str = "", profile_id: str = ""
) -> tuple[str, str]:
    if scope is not None and not isinstance(scope, str):
        raise ValueError(f"invalid lesson scope: {scope}")
    normalized = _strip(scope) or SCOPE_ROLE
    scope_id, profile_id = _strip(scope_id), _strip(profile_id)
    if normalized == SCOPE_PROFILE:
        if not (profile_id or scope_id):
            raise ValueError("profile_id is required for profile scope")
        if profile_id and scope_id and profile_id != scope_id:
            raise ValueError("profile_id and scope_id must match")
        return SCOPE_PROFILE, profile_id or scope_id
    if normalized == SCOPE_ROLE:
        if scope_id and scope_id != agent_id:
            raise ValueError("role scope must use the lesson agent id")
        if profile_id:
            raise ValueError("profile_id is only valid for profile scope")
        return SCOPE_ROLE, agent_id
    if normalized == SCOPE_SHARED:
        if scope_id or profile_id:
            raise ValueError("shared scope must not include scope_id or profile_id")
        return SCOPE_SHARED, ""
    raise ValueError(f"invalid lesson scope: {scope}")


def _scope_key(scope: str, scope_id: str) -> str:
    if scope == SCOPE_PROFILE:
        return f"profile:{scope_id}"
    return SCOPE_SHARED if scope == SCOPE_SHARED else scope_id


def _normalize_approval(
    approval: dict | None, approved_by: str = "", delegated_by: str = "", note: str = ""
) -> dict:
    approval = approval if isinstance(approval, dict) else {}
    approved_by = (
        _strip(approved_by)
        or _strip(approval.get("approved_by"))
        or _strip(approval.get("approver"))
    )
    delegated_by = _strip(delegated_by) or _strip(approval.get("delegated_by"))
    if not approved_by:
        raise ApprovalRequiredError(
            "promotion to shared requires an explicit approval record"
        )
    owner_names = ("vimal", "vimal menon")
    if " ".join(approved_by.casefold().split()) in owner_names:
        role = "owner"
    elif " ".join(delegated_by.casefold().split()) in owner_names:
        role = "delegate"
    else:
        raise ApprovalRequiredError(
            "promotion to shared requires approval by Vimal or a delegate named by Vimal"
        )
    return {
        "id": uuid4().hex[:12],
        "approved_by": approved_by,
        "role": role,
        "delegated_by": delegated_by if role == "delegate" else "",
        "note": _strip(note) or _strip(approval.get("note")),
        "approved_at": _strip(approval.get("approved_at")) or _now(),
    }


def _normalize_provenance(
    source_outcome_id: object, evidence: object, provenance: object
) -> dict[str, str | list[str]]:
    nested = provenance if isinstance(provenance, dict) else {"evidence": provenance}
    normalized: dict[str, str | list[str]] = {
        "source_outcome_id": _strip(source_outcome_id)
        or _strip(nested.get("source_outcome_id")),
        "evidence": _strip(evidence) or _strip(nested.get("evidence")),
    }
    if suggestion_id := _strip(nested.get("suggestion_id")):
        normalized["suggestion_id"] = suggestion_id
    if isinstance(ids := nested.get("outcome_ids"), list):
        normalized["outcome_ids"] = list(
            dict.fromkeys(item for value in ids if (item := _strip(value)))
        )
    return normalized


def _coerce_count(value: object, default: int = 0) -> int:
    # Clio serializes DynamoDB Decimal values as strings.
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        try:
            return max(0, int(value))
        except ValueError:
            pass
    return default


def _creation_event(at: str, scope: str, scope_id: str) -> dict:
    return {
        "version": 1,
        "action": "created",
        "at": at,
        "scope": scope,
        "scope_id": scope_id,
    }


def _coerce_lessons(doc: object, key: str) -> list[dict]:
    entries = doc.get("lessons") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        return []

    if key == SCOPE_SHARED:
        fallback_scope, fallback_id, fallback_agent = SCOPE_SHARED, "", ""
    elif key.startswith("profile:"):
        fallback_scope, fallback_id, fallback_agent = (
            SCOPE_PROFILE,
            key[len("profile:") :],
            "",
        )
    else:
        fallback_scope, fallback_id, fallback_agent = SCOPE_ROLE, key, key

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
        agent_id = _strip(entry.get("agent_id")) or fallback_agent
        scope = _strip(entry.get("scope"))
        if scope not in SCOPES:
            scope = fallback_scope
        if scope == SCOPE_PROFILE:
            scope_id = (
                _strip(entry.get("scope_id"))
                or _strip(entry.get("profile_id"))
                or (fallback_id if fallback_scope == SCOPE_PROFILE else "")
            )
            if not scope_id:
                scope = fallback_scope
        if scope == SCOPE_ROLE:
            scope_id = agent_id
        elif scope == SCOPE_SHARED:
            scope_id = ""
        created_at = _strip(entry.get("created_at"))
        history = entry.get("history")
        if not isinstance(history, list):
            history = (
                [_creation_event(created_at, scope, scope_id)] if created_at else []
            )
        else:
            history = [
                (
                    {
                        **event,
                        **{
                            field: _coerce_count(event[field])
                            for field in ("version", "from_version", "to_version")
                            if field in event
                            and isinstance(event[field], str)
                            and event[field].isdigit()
                        },
                    }
                    if isinstance(event, dict)
                    else event
                )
                for event in history
            ]
        approvals = entry.get("approvals")
        lessons.append(
            {
                **entry,
                "id": lesson_id,
                "agent_id": agent_id,
                "text": text,
                "source_outcome_id": provenance["source_outcome_id"],
                "evidence": provenance["evidence"],
                "provenance": provenance,
                "created_at": created_at,
                "hit_count": _coerce_count(entry.get("hit_count")),
                "status": (
                    STATUS_RETIRED
                    if entry.get("status") == STATUS_RETIRED
                    else STATUS_ACTIVE
                ),
                "retired_at": _strip(entry.get("retired_at")) or None,
                "scope": scope,
                "scope_id": scope_id,
                "profile_id": scope_id if scope == SCOPE_PROFILE else "",
                "evidence_count": _coerce_count(
                    entry.get("evidence_count"), int(any(provenance.values()))
                ),
                "version": max(1, _coerce_count(entry.get("version"))),
                "updated_at": _strip(entry.get("updated_at")) or created_at,
                "approvals": approvals.copy() if isinstance(approvals, list) else [],
                "history": history,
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
    scope: str | None = None,
    scope_id: str = "",
    profile_id: str = "",
    evidence_count: int = 1,
) -> dict:
    agent_id = _normalize_agent_id(agent_id)
    text = _strip(text)
    if not text:
        raise ValueError("lesson text is required")
    provenance = _normalize_provenance(source_outcome_id, evidence, provenance)
    if not any(provenance.values()):
        raise ValueError("provenance is required (source_outcome_id or evidence)")
    scope, scope_id = _normalize_scope(agent_id, scope, scope_id, profile_id)
    if (
        not isinstance(evidence_count, int)
        or isinstance(evidence_count, bool)
        or evidence_count < 0
    ):
        raise ValueError("evidence_count must be a non-negative integer")

    key = _scope_key(scope, scope_id)
    lessons = await _read_lessons(key)
    now = _now()
    lesson = {
        "id": uuid4().hex[:12],
        "agent_id": agent_id,
        "text": text,
        "source_outcome_id": provenance["source_outcome_id"],
        "evidence": provenance["evidence"],
        "provenance": provenance,
        "created_at": now,
        "hit_count": 0,
        "status": STATUS_ACTIVE,
        "retired_at": None,
        "scope": scope,
        "scope_id": scope_id,
        "profile_id": scope_id if scope == SCOPE_PROFILE else "",
        "evidence_count": evidence_count,
        "version": 1,
        "updated_at": now,
        "approvals": [],
        "history": [_creation_event(now, scope, scope_id)],
    }
    lessons.append(lesson)
    await _save_lessons(key, lessons, now)
    return lesson


async def list_lessons(
    agent_id: str,
    status: str | None = None,
    *,
    scope: str | None = None,
    scope_id: str = "",
    profile_id: str = "",
) -> list[dict]:
    key = _normalize_agent_id(agent_id)
    if status not in (None, STATUS_ACTIVE, STATUS_RETIRED):
        raise ValueError("invalid lesson status")
    target = None
    if scope is not None:
        scope, scope_id = _normalize_scope(key, scope, scope_id, profile_id)
        target = (scope, scope_id)
        key = _scope_key(*target)
    lessons = await _read_lessons(key)
    return sorted(
        (
            lesson
            for lesson in lessons
            if (status is None or lesson["status"] == status)
            and (target is None or (lesson["scope"], lesson["scope_id"]) == target)
        ),
        key=lambda lesson: lesson["created_at"],
        reverse=True,
    )


async def _locate_lesson(
    agent_id: str,
    lesson_id: str,
    *,
    scope: str | None = None,
    scope_id: str = "",
    profile_id: str = "",
    extra_profile_ids: tuple[str, ...] = (),
) -> tuple[str, list[dict], int]:
    agent_id = _normalize_agent_id(agent_id)
    lesson_id = _strip(lesson_id)
    if not lesson_id:
        raise ValueError("lesson_id is required")
    keys = [agent_id, SCOPE_SHARED]
    if scope is not None:
        keys.insert(
            0, _scope_key(*_normalize_scope(agent_id, scope, scope_id, profile_id))
        )
    keys.extend(
        _scope_key(SCOPE_PROFILE, profile)
        for profile in map(_strip, (profile_id, *extra_profile_ids))
        if profile
    )
    for key in dict.fromkeys(keys):
        lessons = await _read_lessons(key)
        for index, lesson in enumerate(lessons):
            if lesson["id"] == lesson_id and lesson["agent_id"] == agent_id:
                return key, lessons, index
    raise AgentLessonNotFoundError(f"lesson {lesson_id} not found")


def _record_mutation(lesson: dict, action: str, now: str, **details) -> None:
    old_version = lesson["version"]
    version = old_version + 1
    lesson.update(version=version, updated_at=now)
    lesson["history"].append(
        {
            "version": version,
            "action": action,
            "at": now,
            "scope": lesson["scope"],
            "scope_id": lesson["scope_id"],
            "from_version": old_version,
            "to_version": version,
            **details,
        }
    )


async def retire_lesson(agent_id: str, lesson_id: str, *, profile_id: str = "") -> dict:
    key, lessons, index = await _locate_lesson(
        agent_id, lesson_id, profile_id=profile_id
    )
    lesson = lessons[index]
    if lesson["status"] != STATUS_RETIRED:
        now = _now()
        lesson.update(status=STATUS_RETIRED, retired_at=now)
        _record_mutation(
            lesson, "retired", now, from_status=STATUS_ACTIVE, to_status=STATUS_RETIRED
        )
        await _save_lessons(key, lessons, now)
    return lesson


async def _move_lesson(
    key: str,
    lessons: list[dict],
    index: int,
    scope: str,
    scope_id: str,
    action: str,
    **details,
) -> dict:
    target_key = _scope_key(scope, scope_id)
    target = await _read_lessons(target_key) if target_key != key else lessons
    lesson = lessons[index]
    now = _now()
    old_scope, old_scope_id = lesson["scope"], lesson["scope_id"]
    lesson.update(
        scope=scope,
        scope_id=scope_id,
        profile_id=scope_id if scope == SCOPE_PROFILE else "",
    )
    _record_mutation(
        lesson,
        action,
        now,
        from_scope=old_scope,
        from_scope_id=old_scope_id,
        to_scope=scope,
        to_scope_id=scope_id,
        **details,
    )
    if "approval" in details:
        lesson["approvals"].append(details["approval"])
    if target_key == key:
        await _save_lessons(key, lessons, now)
    else:
        # A failed source write can leave both copies. Never overwrite that history.
        if any(item["id"] == lesson["id"] for item in target):
            raise UpstreamError("lesson already exists in the destination document")
        await _save_lessons(target_key, [*target, lesson], now)
        await _save_lessons(key, lessons[:index] + lessons[index + 1 :], now)
    return lesson


async def promote_lesson(
    agent_id: str,
    lesson_id: str,
    *,
    approval: dict | None = None,
    approved_by: str = "",
    delegated_by: str = "",
    note: str = "",
    profile_id: str = "",
) -> dict:
    key, lessons, index = await _locate_lesson(
        agent_id, lesson_id, profile_id=profile_id
    )
    if lessons[index]["scope"] not in (SCOPE_PROFILE, SCOPE_ROLE):
        raise ValueError("only profile or role lessons can be promoted to shared")
    record = _normalize_approval(approval, approved_by, delegated_by, note)
    return await _move_lesson(
        key, lessons, index, SCOPE_SHARED, "", "promoted", approval=record
    )


async def demote_lesson(
    agent_id: str,
    lesson_id: str,
    *,
    scope: str,
    scope_id: str = "",
    profile_id: str = "",
    reason: str = "",
    source_profile_id: str = "",
    extra_profile_ids: tuple[str, ...] = (),
) -> dict:
    agent_id = _normalize_agent_id(agent_id)
    key, lessons, index = await _locate_lesson(
        agent_id,
        lesson_id,
        profile_id=source_profile_id,
        extra_profile_ids=(profile_id, *extra_profile_ids),
    )
    scope, scope_id = _normalize_scope(agent_id, scope, scope_id, profile_id)
    if scope == SCOPE_SHARED:
        raise ValueError("demotion target must be role or profile")
    current = lessons[index]["scope"]
    # Demoting shared lessons narrows their audience, regardless of prompt order.
    if current != SCOPE_SHARED and not (
        current == SCOPE_PROFILE and scope == SCOPE_ROLE
    ):
        raise ValueError("demotion must lower scope precedence")
    return await _move_lesson(
        key, lessons, index, scope, scope_id, "demoted", reason=reason
    )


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


async def _active_scope_lessons(scope: str, scope_id: str) -> list[dict]:
    key = _scope_key(scope, scope_id)
    try:
        lessons = await _read_lessons(key)
    except UpstreamError as exc:
        logger.warning("Could not load lessons for %s: %s", key, exc)
        return []
    return sorted(
        (
            lesson
            for lesson in lessons
            if lesson["status"] == STATUS_ACTIVE
            and (lesson["scope"], lesson["scope_id"]) == (scope, scope_id)
        ),
        key=lambda lesson: (lesson["hit_count"], lesson["created_at"]),
        reverse=True,
    )


def _lesson_kill_switch(doc: object) -> dict:
    data = doc if isinstance(doc, dict) else {}
    nested = data.get("scopes")
    nested = nested if isinstance(nested, dict) else {}
    scopes = {}
    for source in (nested, data):
        for key, value in source.items():
            name, _, target = key.partition(":")
            if value is True and (
                (name in (SCOPE_ROLE, SCOPE_PROFILE) and target) or key == SCOPE_SHARED
            ):
                scopes[key] = True
    for scope, bucket in ((SCOPE_ROLE, "roles"), (SCOPE_PROFILE, "profiles")):
        entries = data.get(bucket)
        if isinstance(entries, list):
            scopes.update(
                {
                    f"{scope}:{item}": True
                    for value in entries
                    if (item := _strip(value))
                }
            )
    global_disabled = (
        doc is True or data.get("global") is True or nested.get("global") is True
    )
    return {
        "global": global_disabled,
        "roles": sorted(
            key.split(":", 1)[1] for key in scopes if key.startswith("role:")
        ),
        "profiles": sorted(
            key.split(":", 1)[1] for key in scopes if key.startswith("profile:")
        ),
        "shared": SCOPE_SHARED in scopes,
        "scopes": scopes,
        "disabled": global_disabled or bool(scopes),
        "reason": _strip(data.get("reason")),
        "updated_at": _strip(data.get("updated_at")),
    }


async def get_lesson_kill_switch() -> dict:
    return _lesson_kill_switch(
        await get_item(LESSON_SETTINGS_APP, LESSON_KILL_SWITCH_ID)
    )


async def set_lesson_kill_switch(
    scope: str,
    scope_id: str = "",
    disabled: bool = True,
    *,
    reason: str = "",
    agent_id: str = "",
    profile_id: str = "",
) -> dict:
    name, separator, inline_id = _strip(scope).partition(":")
    scope_id, agent_id, profile_id = map(_strip, (scope_id, agent_id, profile_id))
    ids = {value for value in (inline_id, scope_id, agent_id, profile_id) if value}
    if name not in (*SCOPES, "global"):
        raise ValueError(f"invalid lesson kill switch scope: {scope}")
    if (
        (separator and not inline_id)
        or (agent_id and name != SCOPE_ROLE)
        or (profile_id and name != SCOPE_PROFILE)
        or len(ids) != int(name in (SCOPE_ROLE, SCOPE_PROFILE))
    ):
        raise ValueError(f"invalid scope_id for {name} kill switch")
    if not isinstance(disabled, bool):
        raise ValueError("disabled must be a boolean")
    key = f"{name}:{next(iter(ids))}" if ids else name
    current = await get_lesson_kill_switch()
    scopes = current["scopes"]
    if key == "global":
        current["global"] = disabled
    elif disabled:
        scopes[key] = True
    else:
        scopes.pop(key, None)
    config = _lesson_kill_switch(
        {
            "global": current["global"],
            "scopes": scopes,
            "reason": reason,
            "updated_at": _now(),
        }
    )
    try:
        await put_item(
            LESSON_SETTINGS_APP,
            LESSON_KILL_SWITCH_ID,
            **{
                field: config[field]
                for field in (
                    "global",
                    "roles",
                    "profiles",
                    "shared",
                    "scopes",
                    "reason",
                    "updated_at",
                )
            },
        )
    except (httpx.HTTPError, JSONDecodeError) as exc:
        raise UpstreamError("Clio failed to save lesson kill switch") from exc
    return config


async def clear_lesson_kill_switch(scope: str, scope_id: str = "", **kwargs) -> dict:
    return await set_lesson_kill_switch(scope, scope_id, disabled=False, **kwargs)


async def lessons_precedence(
    agent_id: str,
    profile_id: str | None = None,
    *,
    kill_switch: bool | dict | None = None,
) -> dict:
    key = _normalize_agent_id(agent_id)
    profile_id = _strip(profile_id) or None
    targets = {SCOPE_ROLE: key, SCOPE_SHARED: ""}
    if profile_id:
        targets[SCOPE_PROFILE] = profile_id
    try:
        config = (
            await get_lesson_kill_switch()
            if kill_switch is None
            else _lesson_kill_switch(kill_switch)
        )
    except UpstreamError as exc:
        logger.warning("Could not load lesson kill switch: %s", exc)
        config = _lesson_kill_switch(None)
    disabled_scopes = {
        scope if scope == SCOPE_SHARED else f"{scope}:{targets[scope]}"
        for scope in targets
        if config["global"]
        or config["scopes"].get(
            scope if scope == SCOPE_SHARED else f"{scope}:{targets[scope]}"
        )
    }
    scopes = [
        (rank, scope, targets[scope])
        for rank, scope in enumerate(SCOPE_PRECEDENCE)
        if scope in targets
    ]
    batches = await asyncio.gather(
        *(
            (
                _active_scope_lessons(scope, scope_id)
                if (scope if scope == SCOPE_SHARED else f"{scope}:{scope_id}")
                not in disabled_scopes
                else asyncio.sleep(0, result=[])
            )
            for _, scope, scope_id in scopes
        )
    )
    groups = [
        {"scope": scope, "scope_id": scope_id, "rank": rank, "items": items}
        for (rank, scope, scope_id), items in zip(scopes, batches)
    ]
    return {
        "agent_id": key,
        "profile_id": profile_id,
        "precedence": list(SCOPE_PRECEDENCE),
        "groups": groups,
        "items": [lesson for batch in batches for lesson in batch],
    }


async def lessons_for_agent(
    agent_id: str,
    limit: int | None = None,
    *,
    profile_id: str | None = None,
    max_per_scope: int | None = None,
    kill_switch: bool | dict | None = None,
) -> list[dict]:
    key = _normalize_agent_id(agent_id)
    if limit is None:
        limit = MAX_LESSONS if key == "ux-designer" else DEFAULT_LIMIT
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise ValueError("limit must be an integer")
    if limit <= 0:
        return []
    if max_per_scope is None and key == "ux-designer":
        max_per_scope = UX_MAX_LESSONS_PER_SCOPE
    if max_per_scope is not None and (
        not isinstance(max_per_scope, int)
        or isinstance(max_per_scope, bool)
        or max_per_scope < 0
    ):
        raise ValueError("max_per_scope must be a non-negative integer")
    kwargs = {} if kill_switch is None else {"kill_switch": kill_switch}
    precedence = await lessons_precedence(key, profile_id=profile_id, **kwargs)
    lessons = [
        lesson
        for group in precedence["groups"]
        for lesson in group["items"][:max_per_scope]
    ]
    return _bounded_lessons(lessons, min(limit, MAX_LESSONS))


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


def clear_last_injected_lessons(agent_id: str, profile_id: str | None) -> None:
    entries = _last_injected_lessons.get().copy()
    entries.pop((_strip(agent_id), _strip(profile_id)), None)
    _last_injected_lessons.set(entries)


def get_last_injected_lessons(agent_id: str, profile_id: str | None) -> list[dict]:
    lessons = _last_injected_lessons.get().get(
        (_strip(agent_id), _strip(profile_id)), []
    )
    return [lesson.copy() for lesson in lessons]


async def inject_lessons(
    agent_id: str,
    system_prompt: str = "",
    *,
    limit: int | None = None,
    profile_id: str | None = None,
    max_per_scope: int | None = None,
    kill_switch: bool | dict | None = None,
) -> str:
    clear_last_injected_lessons(agent_id, profile_id)
    try:
        kwargs = {
            name: value
            for name, value in (
                ("profile_id", profile_id),
                ("max_per_scope", max_per_scope),
                ("kill_switch", kill_switch),
            )
            if value is not None
        }
        if limit is None and _strip(agent_id) == "ux-designer":
            limit = MAX_LESSONS
        lessons = await asyncio.wait_for(
            lessons_for_agent(
                agent_id, DEFAULT_LIMIT if limit is None else limit, **kwargs
            ),
            timeout=PROMPT_LOOKUP_TIMEOUT,
        )
        lessons = _bounded_lessons(lessons, MAX_LESSONS)
        prompt = apply_lessons(system_prompt, lessons)
    except Exception as exc:
        logger.warning("Could not inject lessons for %s: %r", agent_id, exc)
        return system_prompt
    if lessons:
        key = (_strip(agent_id), _strip(profile_id))
        _last_injected_lessons.set({**_last_injected_lessons.get(), key: lessons})
        if key[0] == "ux-designer":
            await fail_soft_call(
                _observe_ux_injection, key[1], len(lessons), level=logging.WARNING
            )
    return prompt


def _observe_ux_injection(profile_id: str, count: int) -> None:
    from ux_guardrails import observe_ux_lessons_injected

    observe_ux_lessons_injected(profile_id, count)


async def inject_active_lessons(
    agent_id: str,
    system_prompt: str = "",
    *,
    limit: int | None = None,
    profile_id: str | None = None,
    max_per_scope: int | None = None,
    kill_switch: bool | dict | None = None,
) -> str:
    """Inject lessons for the agent using the active Oracle scope profile when unset."""
    if profile_id is None:
        try:
            import scope_profiles

            context = await asyncio.wait_for(
                scope_profiles.get_active_profile_focus(),
                timeout=PROMPT_LOOKUP_TIMEOUT,
            )
            profile_id = context.get("profile") or None
        except Exception as exc:  # profile lookup is best-effort
            logger.warning("Could not resolve active profile for lessons: %r", exc)
            profile_id = None
    kwargs = {
        name: value
        for name, value in (
            ("max_per_scope", max_per_scope),
            ("kill_switch", kill_switch),
        )
        if value is not None
    }
    return await inject_lessons(
        agent_id, system_prompt, limit=limit, profile_id=profile_id, **kwargs
    )


inject_agent_lessons = inject_lessons
inject_active_agent_lessons = inject_active_lessons
