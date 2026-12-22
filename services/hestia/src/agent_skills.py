"""Versioned Clio-backed skills and effective system prompts for Hestia."""

import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from json import JSONDecodeError, dumps
from uuid import uuid4

import httpx
from athena_client import UpstreamError
from clio_client import get_item_strict as get_item
from clio_client import put_item, query_items

AGENT_SKILLS_APP = "agent-skills"
SKILL_SNAPSHOT_APP = "effective-prompt-snapshots"
SKILL_SETTINGS_APP = "skill-settings"
SCOPE_PROFILE_ROLE = "profile_role"
SCOPE_ROLE = "role"
SCOPE_PROFILE = "profile"
SCOPE_SHARED = "shared"
SCOPE_PRECEDENCE = SCOPES = (
    SCOPE_PROFILE_ROLE,
    SCOPE_ROLE,
    SCOPE_PROFILE,
    SCOPE_SHARED,
)
STATUS_ACTIVE = "active"
STATUS_RETIRED = "retired"
SKILLS_HEADING = "Skills available for this task:"
DEFAULT_MAX_PER_SCOPE = 5
DEFAULT_MAX_CHARS_PER_SCOPE = 2000
DEFAULT_MAX_SKILL_CHARS = 800
DEFAULT_MAX_TOTAL_CHARS = 4000
MAX_SKILLS = 20
PROMPT_LOOKUP_TIMEOUT = 1.0

_PROFILE_SCOPES = (SCOPE_PROFILE_ROLE, SCOPE_PROFILE)
_SCOPE_ALIASES = dict.fromkeys(
    ("profile+role", "profile-role", "profile+role-specific"), SCOPE_PROFILE_ROLE
)
_KILL_BUCKETS = {
    SCOPE_ROLE: "roles",
    SCOPE_PROFILE: "profiles",
    SCOPE_PROFILE_ROLE: "profile_roles",
}
_KILL_KEY = "kill-switch"
_CLIO_ERRORS = (UpstreamError, httpx.HTTPError, JSONDecodeError)
logger = logging.getLogger(__name__)


class SkillNotFoundError(ValueError):
    """The skill does not exist in the requested scope(s)."""


class InvalidScopeError(ValueError):
    """The requested scope and identifiers do not agree."""


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _required(value: object, field: str) -> str:
    if not (value := _strip(value)):
        raise ValueError(f"{field} is required")
    return value


def _timestamp(now: datetime | str | None = None) -> str:
    if isinstance(now, str):
        return now
    return (now or datetime.now(timezone.utc)).isoformat()


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _version(value: object) -> int:
    if isinstance(value, (int, str, Decimal)) and not isinstance(value, bool):
        try:
            return max(1, int(value))
        except (ValueError, OverflowError):
            pass
    return 1


def _scope_name(scope: object) -> str:
    name = _strip(scope).lower()
    return _SCOPE_ALIASES.get(name, name)


def normalize_scope(
    agent_id: str, scope: str | None = None, scope_id: str = "", profile_id: str = ""
) -> tuple[str, str]:
    agent_id = _required(agent_id, "agent_id")
    scope_id, profile_id = _strip(scope_id), _strip(profile_id)
    name = (
        _scope_name(scope)
        if scope is not None
        else (SCOPE_PROFILE_ROLE if profile_id else SCOPE_ROLE)
    )
    if name in _PROFILE_SCOPES:
        if not (profile_id or scope_id):
            raise InvalidScopeError(f"profile_id is required for {name} scope")
        if profile_id and scope_id and profile_id != scope_id:
            raise InvalidScopeError("profile_id and scope_id must match")
        return name, profile_id or scope_id
    if name == SCOPE_ROLE:
        if profile_id:
            raise InvalidScopeError(
                "profile_id is only valid for profile_role or profile scope"
            )
        if scope_id and scope_id != agent_id:
            raise InvalidScopeError("role scope_id must match agent_id")
        return name, agent_id
    if name == SCOPE_SHARED:
        if scope_id or profile_id:
            raise InvalidScopeError(
                "shared scope must not include scope_id or profile_id"
            )
        return name, ""
    raise InvalidScopeError(f"invalid skill scope: {scope}")


def scope_key(scope: str, scope_id: str, agent_id: str = "") -> str:
    if scope == SCOPE_PROFILE_ROLE:
        return f"{agent_id}:profile:{scope_id}"
    if scope == SCOPE_PROFILE:
        return f"profile:{scope_id}"
    if scope == SCOPE_ROLE:
        return agent_id or scope_id
    if scope == SCOPE_SHARED:
        return SCOPE_SHARED
    raise InvalidScopeError(f"invalid skill scope: {scope}")


_scope_key = scope_key


def prompt_digest(prompt: str) -> str:
    return sha256(prompt.encode()).hexdigest()


def skill_digest(skill: dict) -> str:
    return prompt_digest(
        f"{skill['name']}\n{skill.get('version', 1)}\n{skill['content']}"
    )


def is_enhanced(skill: dict) -> bool:
    """A skill is enhanced when it is active and has been revised past v1."""
    return skill.get("status") == STATUS_ACTIVE and _version(skill.get("version")) > 1


def _event(
    version: int,
    action: str,
    at: str,
    scope: str,
    scope_id: str,
    actor: str = "",
) -> dict:
    return {
        "version": version,
        "action": action,
        "at": at,
        "scope": scope,
        "scope_id": scope_id,
        "actor": actor,
    }


def _coerce_skills(
    doc: object,
    key: str,
    fallback_scope: str | None = None,
    fallback_agent: str = "",
    fallback_profile: str = "",
) -> list[dict]:
    entries = doc.get("skills") if isinstance(doc, dict) else doc
    if not isinstance(entries, list):
        return []

    if fallback_scope is None:
        if key == SCOPE_SHARED:
            fallback_scope = SCOPE_SHARED
        elif key.startswith("profile:"):
            fallback_scope = SCOPE_PROFILE
            fallback_profile = key.removeprefix("profile:")
        elif ":profile:" in key:
            fallback_scope = SCOPE_PROFILE_ROLE
            fallback_agent, fallback_profile = key.split(":profile:", 1)
        else:
            fallback_scope, fallback_agent = SCOPE_ROLE, key

    skills = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        skill_id, name = _strip(entry.get("id")), _strip(entry.get("name"))
        content = _strip(entry.get("content")) or _strip(entry.get("text"))
        if not (skill_id and name and content):
            continue
        scope = _scope_name(entry.get("scope")) or fallback_scope
        agent = _strip(entry.get("agent_id")) or fallback_agent
        profile = _strip(entry.get("profile_id"))
        scope_id = _strip(entry.get("scope_id"))
        if scope in _PROFILE_SCOPES:
            scope_id = scope_id or profile or fallback_profile
            profile = profile or scope_id
        elif scope == SCOPE_ROLE:
            scope_id = scope_id or agent
        version = _version(entry.get("version"))
        created_at = _strip(entry.get("created_at"))
        created_by = _strip(entry.get("created_by")) or agent
        updated_by = _strip(entry.get("updated_by")) or created_by
        history = entry.get("history")
        if isinstance(history, list):
            history = [
                {
                    **event,
                    "actor": _strip(event.get("actor"))
                    or (created_by if event.get("action") == "created" else updated_by),
                    **{
                        field: _version(event[field])
                        for field in ("version", "from_version", "to_version")
                        if field in event
                    },
                }
                for event in history
                if isinstance(event, dict)
            ]
        else:
            history = (
                [
                    _event(
                        version,
                        "created",
                        created_at,
                        scope,
                        scope_id,
                        created_by,
                    )
                ]
                if created_at
                else []
            )
        skill = {
            **entry,
            "id": skill_id,
            "agent_id": agent,
            "name": name,
            "content": content,
            "description": _strip(entry.get("description")),
            "version": version,
            "status": (
                STATUS_RETIRED
                if entry.get("status") == STATUS_RETIRED
                else STATUS_ACTIVE
            ),
            "retired_at": _strip(entry.get("retired_at")) or None,
            "scope": scope,
            "scope_id": scope_id,
            "profile_id": profile,
            "created_at": created_at,
            "updated_at": _strip(entry.get("updated_at")) or created_at,
            "created_by": created_by,
            "updated_by": updated_by,
            "history": history,
        }
        skill["digest"] = _strip(entry.get("digest")) or skill_digest(skill)
        skills.append(skill)
    return skills


async def _read_skills(key: str) -> list[dict]:
    return _coerce_skills(await get_item(AGENT_SKILLS_APP, key), key)


async def _save_document(app: str, key: str, error: str, **fields) -> None:
    try:
        await put_item(app, key, **fields)
    except _CLIO_ERRORS as exc:
        raise UpstreamError(f"Clio failed to save {error}") from exc


async def _save_skills(key: str, skills: list[dict], now: str) -> None:
    # shortcut: whole-document writes can race; use conditional updates for concurrent writers.
    await _save_document(
        AGENT_SKILLS_APP, key, "agent skills", skills=skills, updated_at=now
    )


async def add_skill(
    agent_id: str,
    name: str,
    content: str,
    *,
    description: str = "",
    scope: str | None = None,
    scope_id: str = "",
    profile_id: str = "",
    version: int = 1,
    digest_run_id: str = "",
    actor: str | None = None,
) -> dict:
    agent_id = _required(agent_id, "agent_id")
    actor = _strip(actor) or agent_id
    name, content = _required(name, "skill name"), _required(content, "skill content")
    version = _positive_int(version, "version")
    scope, scope_id = normalize_scope(agent_id, scope, scope_id, profile_id)
    key = scope_key(scope, scope_id, agent_id)
    skills = await _read_skills(key)
    now = _timestamp()
    skill = {
        "id": uuid4().hex[:12],
        "agent_id": agent_id,
        "name": name,
        "content": content,
        "description": _strip(description),
        "version": version,
        "status": STATUS_ACTIVE,
        "retired_at": None,
        "scope": scope,
        "scope_id": scope_id,
        "profile_id": scope_id if scope in _PROFILE_SCOPES else "",
        "created_at": now,
        "updated_at": now,
        "created_by": actor,
        "updated_by": actor,
        "history": [_event(version, "created", now, scope, scope_id, actor)],
    }
    if digest_run_id:
        skill["digest_run_id"] = digest_run_id
    skill["digest"] = skill_digest(skill)
    await _save_skills(key, [*skills, skill], now)
    return skill


def _targets(agent_id: str, profile_id: str) -> list[tuple[str, str]]:
    ids = {SCOPE_ROLE: agent_id, SCOPE_SHARED: ""}
    if profile_id:
        ids.update(dict.fromkeys(_PROFILE_SCOPES, profile_id))
    return [(scope, ids[scope]) for scope in SCOPES if scope in ids]


def _matches(
    skill: dict, scope: str, scope_id: str, agent_id: str, profile_id: str
) -> bool:
    return (
        skill["scope"] == scope
        and skill["scope_id"] == scope_id
        and skill["agent_id"] in ("", agent_id)
        and (
            skill["profile_id"] == scope_id
            if scope in _PROFILE_SCOPES
            else skill["profile_id"] in ("", profile_id)
        )
    )


def _sort_key(skill: dict) -> tuple[str, str, str]:
    return skill["updated_at"], skill["created_at"], skill["id"]


async def list_skills(
    agent_id: str,
    status: str | None = None,
    *,
    profile_id: str | None = None,
    scope: str | None = None,
    scope_id: str = "",
    include_retired: bool = False,
) -> list[dict]:
    agent_id, profile = _required(agent_id, "agent_id"), _strip(profile_id)
    if status not in (None, STATUS_ACTIVE, STATUS_RETIRED):
        raise ValueError("invalid skill status")
    targets = (
        [normalize_scope(agent_id, scope, scope_id, profile)]
        if scope is not None
        else _targets(agent_id, profile)
    )
    docs = await asyncio.gather(
        *(_read_skills(scope_key(*target, agent_id)) for target in targets)
    )
    return sorted(
        (
            skill
            for (target_scope, target_id), skills in zip(targets, docs)
            for skill in skills
            if _matches(skill, target_scope, target_id, agent_id, profile)
            and (
                status is None
                and include_retired
                or skill["status"] == (status or STATUS_ACTIVE)
            )
        ),
        key=_sort_key,
        reverse=True,
    )


async def _find_skill(
    agent_id: str, skill_id: str, profile_id: str, scope: str | None, scope_id: str
) -> tuple[str, list[dict], dict]:
    skill_id = _required(skill_id, "skill_id")
    profile_id = _strip(profile_id)
    targets = (
        [normalize_scope(agent_id, scope, scope_id, profile_id)]
        if scope is not None or _strip(scope_id)
        else _targets(agent_id, profile_id)
    )
    for target_scope, target_id in targets:
        key = scope_key(target_scope, target_id, agent_id)
        skills = await _read_skills(key)
        for skill in skills:
            if skill["id"] == skill_id and _matches(
                skill, target_scope, target_id, agent_id, profile_id
            ):
                return key, skills, skill
    raise SkillNotFoundError(f"skill {skill_id} not found")


def _revise_skill(skill: dict, action: str, actor: str, now: str, **details) -> None:
    previous = skill["version"]
    version = previous + 1
    skill.update(updated_at=now, updated_by=actor, version=version)
    skill["digest"] = skill_digest(skill)
    skill["history"].append(
        {
            **_event(version, action, now, skill["scope"], skill["scope_id"], actor),
            "from_version": previous,
            "to_version": version,
            **details,
        }
    )


async def update_skill(
    agent_id: str,
    skill_id: str,
    *,
    name: str | None = None,
    content: str | None = None,
    description: str | None = None,
    actor: str | None = None,
    profile_id: str = "",
    scope: str | None = None,
    scope_id: str = "",
) -> dict:
    agent_id = _required(agent_id, "agent_id")
    fields = {}
    if name is not None:
        fields["name"] = _required(name, "skill name")
    if content is not None:
        fields["content"] = _required(content, "skill content")
    if description is not None:
        fields["description"] = _strip(description)
    if not fields:
        raise ValueError("at least one of name, content, or description is required")

    key, skills, skill = await _find_skill(
        agent_id, skill_id, profile_id, scope, scope_id
    )
    changes = {
        field: {"from": skill[field], "to": value}
        for field, value in fields.items()
        if skill[field] != value
    }
    now = _timestamp()
    skill.update(fields)
    _revise_skill(
        skill,
        "updated",
        _strip(actor) or agent_id,
        now,
        changed_fields=list(changes),
        changes=changes,
    )
    await _save_skills(key, skills, now)
    return skill


async def retire_skill(
    agent_id: str,
    skill_id: str,
    *,
    profile_id: str = "",
    scope: str | None = None,
    scope_id: str = "",
    actor: str | None = None,
) -> dict:
    agent_id = _required(agent_id, "agent_id")
    key, skills, skill = await _find_skill(
        agent_id, skill_id, profile_id, scope, scope_id
    )
    if skill["status"] == STATUS_RETIRED:
        return skill
    now = _timestamp()
    skill.update(status=STATUS_RETIRED, retired_at=now)
    _revise_skill(
        skill,
        "retired",
        _strip(actor) or agent_id,
        now,
        from_status=STATUS_ACTIVE,
        to_status=STATUS_RETIRED,
    )
    await _save_skills(key, skills, now)
    return skill


def _normalize_kill_switch(doc: object) -> dict:
    data = doc if isinstance(doc, dict) else {}
    scopes = data.get("scopes")
    scopes = scopes.copy() if isinstance(scopes, dict) else {}
    for key, value in data.items():
        if (
            isinstance(key, str)
            and key.partition(":")[0] in _KILL_BUCKETS
            and ":" in key
        ):
            if isinstance(value, bool):
                scopes[key] = scopes.get(key) is True or value
    config = {
        "global": doc is True or data.get("global") is True,
        "scopes": {
            key: value
            for key, value in scopes.items()
            if isinstance(key, str) and isinstance(value, bool)
        },
        "reason": _strip(data.get("reason")),
    }
    for bucket in _KILL_BUCKETS.values():
        entries = data.get(bucket)
        config[bucket] = (
            list(dict.fromkeys(item for value in entries if (item := _strip(value))))
            if isinstance(entries, list)
            else []
        )
    if "updated_at" in data:
        config["updated_at"] = _strip(data["updated_at"])
    return _with_disabled(config)


def _with_disabled(config: dict) -> dict:
    return {
        **config,
        "disabled": config["global"]
        or any(config["scopes"].values())
        or any(config[bucket] for bucket in _KILL_BUCKETS.values()),
    }


async def _load_kill_switch(strict: bool = False) -> dict:
    try:
        return _normalize_kill_switch(await get_item(SKILL_SETTINGS_APP, _KILL_KEY))
    except _CLIO_ERRORS as exc:
        if strict:
            raise
        logger.warning("Failed to read skill kill switch: %s", exc)
        return _normalize_kill_switch(None)


async def get_skill_kill_switch() -> dict:
    return await _load_kill_switch()


async def set_skill_kill_switch(
    scope: str,
    scope_id: str = "",
    disabled: bool = True,
    *,
    reason: str = "",
    agent_id: str = "",
    profile_id: str = "",
) -> dict:
    name, _, inline_id = _required(scope, "scope").partition(":")
    name = _scope_name(name)
    scope_id, agent_id, profile_id = map(_strip, (scope_id, agent_id, profile_id))
    if name == SCOPE_PROFILE_ROLE:
        field_id = f"{agent_id}:{profile_id}" if agent_id and profile_id else ""
    elif name == SCOPE_ROLE:
        field_id = agent_id
    elif name == SCOPE_PROFILE:
        field_id = profile_id
    elif name == "global":
        field_id = ""
    else:
        raise InvalidScopeError(f"invalid skill kill switch scope: {scope}")
    ids = set(filter(None, (inline_id, scope_id, field_id)))
    if (name == "global" and (ids or agent_id or profile_id)) or (
        name != "global" and len(ids) != 1
    ):
        raise InvalidScopeError(f"invalid scope_id for {name} kill switch")
    if not isinstance(disabled, bool):
        raise ValueError("disabled must be a boolean")
    target = next(iter(ids), "")
    if name == SCOPE_PROFILE_ROLE and not all(target.partition(":")):
        raise InvalidScopeError(
            "profile_role kill switch requires agent_id and profile_id"
        )
    config = await _load_kill_switch(strict=True)
    config.pop("disabled")
    if name == "global":
        config["global"] = disabled
        config["scopes"].pop("global", None)
    else:
        bucket = _KILL_BUCKETS[name]
        if disabled:
            if target not in config[bucket]:
                config[bucket].append(target)
        else:
            config[bucket] = [value for value in config[bucket] if value != target]
        config["scopes"].pop(f"{name}:{target}", None)
    config.update(reason=_strip(reason), updated_at=_timestamp())
    await _save_document(SKILL_SETTINGS_APP, _KILL_KEY, "skill kill switch", **config)
    return _with_disabled(config)


set_kill_switch = set_skill_kill_switch


async def clear_skill_kill_switch(scope: str, scope_id: str = "", **kwargs) -> dict:
    return await set_skill_kill_switch(scope, scope_id, disabled=False, **kwargs)


def kill_switch_reason(
    config: object, agent_id: str, profile_id: str | None = None
) -> str | None:
    config = _normalize_kill_switch(config)
    scopes = config["scopes"]
    if config["global"] or scopes.get("global"):
        return "global"
    targets = [(SCOPE_ROLE, agent_id)]
    if profile_id:
        targets += [
            (SCOPE_PROFILE, profile_id),
            (SCOPE_PROFILE_ROLE, f"{agent_id}:{profile_id}"),
        ]
    for scope, target in targets:
        if target in config[_KILL_BUCKETS[scope]] or scopes.get(f"{scope}:{target}"):
            return scope
    return None


def kill_switch_disabled(
    config: object, agent_id: str, profile_id: str | None = None
) -> tuple[bool, str | None]:
    reason = kill_switch_reason(config, agent_id, profile_id)
    return reason is not None, reason


def format_skill_line(skill: dict) -> str:
    digest = skill.get("digest") or skill_digest(skill)
    return (
        f"- [{skill['name']} v{skill.get('version', 1)} scope={skill['scope']} "
        f"digest={digest[:12]}] {skill['content']}"
    )


def format_skills_block(skills: list[dict]) -> str:
    return (
        "\n".join([SKILLS_HEADING, *map(format_skill_line, skills)]) if skills else ""
    )


def apply_skills(system_prompt: str, skills: list[dict]) -> str:
    block = format_skills_block(skills)
    return (
        f"{system_prompt}\n\n{block}"
        if system_prompt and block
        else system_prompt or block
    )


async def _active_scope_skills(key: str) -> list[dict]:
    try:
        return await _read_skills(key)
    except _CLIO_ERRORS as exc:
        logger.warning("Failed to read agent skills for %s: %s", key, exc)
        return []


async def resolve_skills(
    agent_id: str,
    profile_id: str | None = None,
    *,
    digest_run_id: str | None = None,
    kill_switch: bool | dict | None = None,
    max_per_scope: int | None = None,
    max_chars_per_scope: int | None = None,
    max_total_chars: int | None = None,
    supplied_scopes: dict | None = None,
    now: datetime | str | None = None,
) -> dict:
    agent_id, profile = _required(agent_id, "agent_id"), _strip(profile_id)
    caps = {
        field: default if value is None else _positive_int(value, field)
        for field, value, default in (
            ("max_per_scope", max_per_scope, DEFAULT_MAX_PER_SCOPE),
            ("max_chars_per_scope", max_chars_per_scope, DEFAULT_MAX_CHARS_PER_SCOPE),
            ("max_total_chars", max_total_chars, DEFAULT_MAX_TOTAL_CHARS),
        )
    }
    config = (
        await get_skill_kill_switch()
        if kill_switch is None
        else _normalize_kill_switch(kill_switch)
    )
    disabled, reason = kill_switch_disabled(config, agent_id, profile)
    targets = _targets(agent_id, profile)
    groups = [
        {"scope": scope, "scope_id": scope_id, "rank": SCOPES.index(scope), "items": []}
        for scope, scope_id in targets
    ]
    selected = []
    if not disabled:
        keys = [scope_key(*target, agent_id) for target in targets]
        if supplied_scopes is None:
            docs = await asyncio.gather(*map(_active_scope_skills, keys))
        else:
            docs = [
                _coerce_skills(
                    supplied_scopes.get(key, supplied_scopes.get(scope)),
                    key,
                    scope,
                    agent_id if scope in (SCOPE_ROLE, SCOPE_PROFILE_ROLE) else "",
                    scope_id if scope in _PROFILE_SCOPES else "",
                )
                for (scope, scope_id), key in zip(targets, keys)
            ]
        seen_names, seen_ids = set(), set()
        total_chars = len(SKILLS_HEADING)
        full = False
        # A profile-specific skill wins conflicts with a role-level skill while
        # the returned groups keep the documented profile+role > role > profile >
        # shared ordering.
        conflict_order = (SCOPE_PROFILE_ROLE, SCOPE_PROFILE, SCOPE_ROLE, SCOPE_SHARED)
        ordered = sorted(
            zip(groups, docs),
            key=lambda pair: conflict_order.index(pair[0]["scope"]),
        )
        for group, skills in ordered:
            scope, scope_id = group["scope"], group["scope_id"]
            scope_chars = 0
            for skill in sorted(skills, key=_sort_key, reverse=True):
                name, skill_id = skill["name"].casefold(), skill["id"]
                if (
                    skill["status"] != STATUS_ACTIVE
                    or not _matches(skill, scope, scope_id, agent_id, profile)
                    or name in seen_names
                    or skill_id in seen_ids
                ):
                    continue
                if len(group["items"]) >= caps["max_per_scope"]:
                    break
                content = skill["content"]
                if len(content) > DEFAULT_MAX_SKILL_CHARS:
                    content = content[: DEFAULT_MAX_SKILL_CHARS - 3] + "..."
                if scope_chars + len(content) > caps["max_chars_per_scope"]:
                    break
                item = {
                    **skill,
                    "content": content,
                    "digest_run_id": digest_run_id or "",
                }
                item["digest"] = skill_digest(item)
                total_chars += 1 + len(format_skill_line(item))
                if total_chars > caps["max_total_chars"] or len(selected) >= MAX_SKILLS:
                    full = True
                    break
                scope_chars += len(content)
                group["items"].append(item)
                selected.append(item)
                seen_names.add(name)
                seen_ids.add(skill_id)
            if full:
                break
    selected = [item for group in groups for item in group["items"]]
    return {
        "agent_id": agent_id,
        "profile_id": profile,
        "precedence": list(SCOPES),
        "precedence_labels": [
            "profile+role" if scope == SCOPE_PROFILE_ROLE else scope for scope in SCOPES
        ],
        "groups": groups,
        "skills": selected,
        "items": selected,
        "disabled": disabled,
        "disabled_by": reason,
        "kill_switch": config,
        "digest_run_id": digest_run_id or "",
        "prompt_block": format_skills_block(selected),
        "caps": caps,
    }


resolve_skills_for_prompt = resolve_skills


async def skills_for_agent(
    agent_id: str, profile_id: str | None = None, **kwargs
) -> list[dict]:
    return (await resolve_skills(agent_id, profile_id, **kwargs))["skills"]


async def record_effective_prompt_snapshot(
    agent_id: str,
    profile_id: str | None,
    prompt: str,
    skills: list[dict],
    *,
    digest_run_id: str | None = None,
    metadata: dict | None = None,
    now: datetime | str | None = None,
) -> dict:
    refs = [
        {
            "id": skill["id"],
            "name": skill["name"],
            "version": skill.get("version", 1),
            "scope": skill["scope"],
            "scope_id": skill.get("scope_id", ""),
            "profile_id": skill.get("profile_id", ""),
            "digest": skill.get("digest") or skill_digest(skill),
            "digest_run_id": digest_run_id or "",
        }
        for skill in skills
    ]
    digests = [ref["digest"] for ref in refs]
    snapshot = {
        "id": uuid4().hex[:12],
        "agent_id": _required(agent_id, "agent_id"),
        "profile_id": _strip(profile_id),
        "digest_run_id": digest_run_id or "",
        "recorded_at": _timestamp(now),
        "effective_prompt": prompt,
        "prompt": prompt,
        "prompt_sha256": prompt_digest(prompt),
        "skills": refs,
        "skill_ids": [ref["id"] for ref in refs],
        "skill_digests": digests,
        "skills_digest": prompt_digest(dumps(sorted(digests))),
        "metadata": metadata or {},
    }
    await _save_document(
        SKILL_SNAPSHOT_APP, snapshot["id"], "effective prompt snapshot", **snapshot
    )
    return snapshot


async def list_effective_prompt_snapshots(
    *, agent_id: str | None = None, digest_run_id: str | None = None, limit: int = 50
) -> list[dict]:
    limit = _positive_int(limit, "limit")
    try:
        items = await query_items(SKILL_SNAPSHOT_APP)
    except _CLIO_ERRORS as exc:
        logger.warning("Failed to list effective prompt snapshots: %s", exc)
        return []
    return sorted(
        (
            item
            for item in items
            if isinstance(item, dict)
            and (agent_id is None or item.get("agent_id") == agent_id)
            and (digest_run_id is None or item.get("digest_run_id") == digest_run_id)
        ),
        key=lambda item: (_strip(item.get("recorded_at")), _strip(item.get("id"))),
        reverse=True,
    )[:limit]


async def get_effective_prompt_snapshot(snapshot_id: str) -> dict | None:
    return await get_item(SKILL_SNAPSHOT_APP, _required(snapshot_id, "snapshot_id"))


async def build_effective_prompt(
    agent_id: str,
    system_prompt: str = "",
    *,
    profile_id: str | None = None,
    digest_run_id: str | None = None,
    kill_switch: bool | dict | None = None,
    max_per_scope: int | None = None,
    max_chars_per_scope: int | None = None,
    max_total_chars: int | None = None,
    record_snapshot: bool = True,
    now: datetime | str | None = None,
) -> dict:
    run_id = digest_run_id or uuid4().hex
    resolved = await asyncio.wait_for(
        resolve_skills(
            agent_id,
            profile_id,
            digest_run_id=run_id,
            kill_switch=kill_switch,
            max_per_scope=max_per_scope,
            max_chars_per_scope=max_chars_per_scope,
            max_total_chars=max_total_chars,
        ),
        timeout=PROMPT_LOOKUP_TIMEOUT,
    )
    skills = resolved["skills"]
    prompt = apply_skills(system_prompt, skills)
    snapshot = None
    if record_snapshot:
        try:
            snapshot = await asyncio.wait_for(
                record_effective_prompt_snapshot(
                    agent_id, profile_id, prompt, skills, digest_run_id=run_id, now=now
                ),
                timeout=PROMPT_LOOKUP_TIMEOUT,
            )
        except (*_CLIO_ERRORS, TimeoutError) as exc:
            logger.warning("Failed to record effective prompt snapshot: %s", exc)
    return {
        "prompt": prompt,
        "snapshot": snapshot,
        "skills": skills,
        "resolved": resolved,
        "digest_run_id": run_id,
        "disabled": resolved["disabled"],
    }


async def inject_skills(
    agent_id: str,
    system_prompt: str = "",
    *,
    profile_id: str | None = None,
    digest_run_id: str | None = None,
    kill_switch: bool | dict | None = None,
    record_snapshot: bool = True,
    **caps,
) -> str:
    try:
        result = await build_effective_prompt(
            agent_id,
            system_prompt,
            profile_id=profile_id,
            digest_run_id=digest_run_id,
            kill_switch=kill_switch,
            record_snapshot=record_snapshot,
            **caps,
        )
        return result["prompt"]
    except (*_CLIO_ERRORS, TimeoutError, ValueError) as exc:
        logger.warning("Failed to inject skills for %s: %s", agent_id, exc)
        return system_prompt


inject_agent_skills = inject_skills
