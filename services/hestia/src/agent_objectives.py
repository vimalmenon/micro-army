"""Versioned, Clio-backed business objectives for Hestia agent roles."""

from datetime import datetime, timezone
from decimal import Decimal
from json import JSONDecodeError

import focus_areas
import httpx
import scope_profiles
from athena_client import UpstreamError
from clio_client import get_item_strict as get_item
from clio_client import put_item

AGENT_OBJECTIVES_APP = "agent-objectives"
SOURCE_PROFILE_INTENT = "profile_intent"
SOURCE_ROLE_DEFAULT = "role_default"
SOURCE_OVERRIDE = "override"
SOURCES = (SOURCE_PROFILE_INTENT, SOURCE_ROLE_DEFAULT, SOURCE_OVERRIDE)
ACTOR_SYSTEM = "system"
_CLIO_ERRORS = (UpstreamError, httpx.HTTPError, JSONDecodeError)

# Legacy hardcoded role catalog. Kept for backward compatibility (existing
# consumers, objective derivation fallbacks and the qa Q&A feature) while the
# 11 active agents are migrated into the configurable registry in
# agent_registry.py (COM-32 / COM-37).
ROLE_CATALOG: dict[str, dict] = {
    "sophia": {
        "name": "Ask Sophia",
        "role": "Knowledge Assistant",
        "responsibilities": (
            "Route requests to the right specialist",
            "Coordinate multi-step work",
        ),
    },
    "product-owner": {
        "name": "Product Owner",
        "role": "Story-level ownership: scope, acceptance criteria, priority and sequencing",
        "responsibilities": (
            "Own the backlog at story level",
            "Break work into stories with acceptance criteria",
            "Choose priority, sequencing and dependencies",
        ),
    },
    "quality-analyst": {
        "name": "Quality Analyst",
        "role": "Independent acceptance-criteria verification and QA sign-off",
        "responsibilities": (
            "Verify every completed story against its structured acceptance criteria",
            "Require clickable evidence (tests/coverage, CI runs, live tag read-back) before sign-off",
            "Send failed reviews back to In Progress with actionable findings",
            "Validate epic-level QA criteria: all child stories Done with individually verified AC, epic-level AC collectively satisfied, no cross-story regressions or gaps, epic rollup closure to Done",
            "Query relevant QA gaps by category before sign-off to check if story addresses open gaps",
            "Create QA gap records when review exposes new systemic issues (not one-off bugs)",
            "Verify API endpoints referenced in story code exist in OpenAPI spec with correct HTTP methods",
        ),
    },
    "code-analyst": {
        "name": "Code Analyst (Apollo)",
        "role": "Code-level decisions: which files change, implementation approach, effort/risk sizing and code review (affected_files, risk, effort)",
        "responsibilities": (
            "Inspect the code and name the affected files",
            "Decide the implementation approach and sizing (effort, risk)",
            "Review story drafts for technical feasibility — no story creation, no priority",
            "Verify authentication patterns match codebase conventions (e.g., fetchAuthSession vs localStorage)",
            "Check for consistency with existing patterns: auth, API calls, error handling, state management",
        ),
    },
    "ux-designer": {
        "name": "UX Designer",
        "role": "Experience-level design ownership across mobile, tablet, desktop and other views: review screens and propose visual/UX improvements",
        "responsibilities": (
            "Review screens across mobile, tablet, desktop and other views",
            "Propose visual and UX improvements grounded in the design-wiki standards and the shared component library",
            "Track whether proposed visual/UX improvements landed",
            "Review information architecture: progress indicators, information density, visual hierarchy, expandable/collapsible patterns",
            "Check reference implementations before sign-off to ensure consistency with existing patterns",
            "Visual/experience decisions only — no code-level decisions, no story creation, no priority",
            "Perform on-demand visual reviews of screenshots via the vision model (COM-6)",
            "Interpret vision model recommendations into actionable feedback for other agents",
        ),
    },
    "blog-writer": {
        "name": "Blog Writer",
        "role": "Blog content pipeline",
        "responsibilities": ("Draft blog content", "Refine content for publication"),
    },
    "youtube-script": {
        "name": "YouTube Script",
        "role": "Video script content pipeline",
        "responsibilities": ("Plan video narratives", "Write presenter-ready scripts"),
    },
    "marketing": {
        "name": "Marketing",
        "role": "Leads, contacts, and subscriber support",
        "responsibilities": (
            "Manage lead-oriented content",
            "Support contact and subscriber workflows",
        ),
    },
    "oracle": {
        "name": "Oracle",
        "role": "Guideline-grounded business decision-maker",
        "responsibilities": (
            "Apply business guidelines",
            "Explain decision recommendations",
        ),
    },
    "qa": {
        "name": "Quality Assurance",
        "role": "Grounded question answering over the wiki",
        "responsibilities": (
            "Answer questions from trusted knowledge",
            "Point out relevant source context",
        ),
    },
    "seo": {
        "name": "SEO Agent",
        "role": "Reviews home.completeautomate.com and vimalmenon.com weekly and on demand, proposing search-visibility improvements",
        "responsibilities": (
            "Crawl home.completeautomate.com and vimalmenon.com",
            "Audit titles, meta descriptions, headings, internal links and Open Graph tags",
            "Propose prioritized search-visibility fixes as site suggestions",
            "Turn approved suggestions into backlog stories for the Product Owner",
        ),
    },
    "content-strategist": {
        "name": "Content Strategist",
        "role": "Reviews site content weekly and on demand for message clarity, audience fit, page structure, CTA strength, and missing or duplicated topics",
        "responsibilities": (
            "Review home.completeautomate.com and vimalmenon.com content weekly and on demand",
            "Assess message clarity, audience fit, page structure and CTA strength",
            "Identify missing or duplicated topics and propose content improvements",
        ),
    },
}

# Agent hierarchy: maps agent_id to parent_id. Oracle is the root (no parent).
ROLE_HIERARCHY: dict[str, str | None] = {
    "oracle": None,  # Root
    "product-owner": "oracle",
    "code-analyst": "product-owner",
    "quality-analyst": "product-owner",
    "seo": "product-owner",
    "ux-designer": "product-owner",
    "sophia": "oracle",
    "blog-writer": "oracle",
    "youtube-script": "oracle",
    "marketing": "oracle",
    "content-strategist": "oracle",
    "qa": "oracle",
}
AGENT_ALIASES = {
    "po": "product-owner",
    "apollo": "code-analyst",
    "ask-sophia": "sophia",
    "content-strategy": "content-strategist",
    "seo-agent": "seo",
}
ROLE_RESPONSIBILITIES = {
    agent_id: list(entry["responsibilities"])
    for agent_id, entry in ROLE_CATALOG.items()
}


class AgentNotFoundError(ValueError):
    """The agent is not in the role catalog."""


class UnknownProfileError(ValueError):
    """The scope profile does not exist."""


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _required(value: object, field: str) -> str:
    if not (value := _strip(value)):
        raise ValueError(f"{field} is required")
    return value


def _strings(value: object) -> list[str]:
    return (
        [text for item in value if (text := _strip(item))]
        if isinstance(value, list)
        else []
    )


def _timestamp(now: datetime | str | None = None) -> str:
    if isinstance(now, str):
        return now
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).isoformat()


def _version(value: object, minimum: int = 1) -> int:
    if isinstance(value, (int, str, Decimal)) and not isinstance(value, bool):
        try:
            return max(minimum, int(value))
        except (ValueError, OverflowError):
            pass
    return minimum


def _profile_name(profile: object) -> str:
    return _strip(profile).lower()


def resolve_agent(agent_id: str) -> tuple[str, dict]:
    name = _required(agent_id, "agent_id").lower()
    canonical = AGENT_ALIASES.get(name, name)
    if canonical not in ROLE_CATALOG:
        raise AgentNotFoundError(f"unknown agent '{name}'")
    return canonical, ROLE_CATALOG[canonical]


def get_parent(agent_id: str) -> str | None:
    """Return the parent agent_id, or None if the agent is the root (Oracle)."""
    canonical, _ = resolve_agent(agent_id)
    return ROLE_HIERARCHY.get(canonical)


def get_children(agent_id: str) -> list[str]:
    """Return the list of direct child agent_ids."""
    canonical, _ = resolve_agent(agent_id)
    return [child for child, parent in ROLE_HIERARCHY.items() if parent == canonical]


def get_root() -> str:
    """Return the root agent_id (Oracle)."""
    for agent_id, parent in ROLE_HIERARCHY.items():
        if parent is None:
            return agent_id
    raise ValueError("No root agent found in hierarchy")


def get_ancestors(agent_id: str) -> list[str]:
    """Return the list of ancestor agent_ids from parent to root."""
    canonical, _ = resolve_agent(agent_id)
    ancestors = []
    current = canonical
    visited = set()
    while True:
        parent = ROLE_HIERARCHY.get(current)
        if parent is None or parent in visited:
            break
        ancestors.append(parent)
        visited.add(parent)
        current = parent
    return ancestors


def get_descendants(agent_id: str) -> list[str]:
    """Return all descendant agent_ids (children, grandchildren, etc.)."""
    canonical, _ = resolve_agent(agent_id)
    descendants = []
    queue = [canonical]
    while queue:
        current = queue.pop(0)
        children = [child for child, parent in ROLE_HIERARCHY.items() if parent == current]
        descendants.extend(children)
        queue.extend(children)
    return descendants


async def resolve_profile(profile: str | None) -> tuple[str, dict]:
    name = _profile_name(profile) or _profile_name(
        await scope_profiles.get_active_profile()
    )
    _required(name, "profile")
    data = await scope_profiles.get_profile(name)
    if data is None:
        raise UnknownProfileError(f"unknown profile '{name}'")
    return name, data


def _business_intent(profile: dict) -> dict:
    intent = profile.get("business_intent")
    return intent if isinstance(intent, dict) else {}


def intent_snapshot(profile: dict) -> dict:
    (what, audience), _ = focus_areas._intent_parts(profile)
    intent = _business_intent(profile)
    return {
        "what": what,
        "audience": audience,
        "goals": _strings(intent.get("goals")),
        "metrics": _strings(intent.get("metrics")),
    }


def derive_objectives(
    agent_id: str, profile: dict | None, *, profile_name: str = ""
) -> list[dict]:
    _, role = resolve_agent(agent_id)
    profile = profile if isinstance(profile, dict) else {}
    _, intent_objectives = focus_areas._intent_parts(profile)
    metrics = _strings(_business_intent(profile).get("metrics"))
    return [
        {
            "text": (
                f"{responsibility}: {intent_objectives[i % len(intent_objectives)]}"
                if intent_objectives
                else responsibility
            ),
            "metric": metrics[i % len(metrics)] if metrics else None,
            "source": (
                SOURCE_PROFILE_INTENT if intent_objectives else SOURCE_ROLE_DEFAULT
            ),
            "responsibility": responsibility,
            "profile": profile_name,
        }
        for i, responsibility in enumerate(role["responsibilities"])
    ]


derive_objectives_for_role = derive_objectives


def role_key(agent_id: str) -> str:
    return agent_id


def profile_key(agent_id: str, profile_id: str) -> str:
    return f"{agent_id}:profile:{profile_id}"


def _source(value: object) -> str:
    return value if isinstance(value, str) and value in SOURCES else SOURCE_ROLE_DEFAULT


def _objective(entry: dict, text: str, source: str, profile: str) -> dict:
    return {
        "text": text,
        "metric": _strip(entry.get("metric")) or None,
        "source": source,
        "responsibility": _strip(entry.get("responsibility")) or None,
        "profile": profile,
    }


async def _load_doc(key: str, agent_id: str, profile_id: str) -> dict | None:
    try:
        doc = await get_item(AGENT_OBJECTIVES_APP, key)
    except _CLIO_ERRORS as exc:
        raise UpstreamError("Clio failed to load agent objectives") from exc
    if not isinstance(doc, dict):
        return None

    objectives = []
    if isinstance(entries := doc.get("objectives"), list):
        for entry in entries:
            if isinstance(entry, dict) and (text := _strip(entry.get("text"))):
                objectives.append(
                    _objective(
                        entry,
                        text,
                        _source(entry.get("source")),
                        _strip(entry.get("profile")) or profile_id,
                    )
                )
    history = []
    if isinstance(events := doc.get("history"), list):
        for event in events:
            if not isinstance(event, dict):
                continue
            event = event.copy()
            for field in ("version", "from_version", "to_version"):
                if field in event:
                    event[field] = _version(
                        event[field], 0 if field == "from_version" else 1
                    )
            history.append(event)

    return {
        "agent_id": _strip(doc.get("agent_id")) or agent_id,
        "profile_id": _strip(doc.get("profile_id")) or profile_id,
        "role": _strip(doc.get("role")),
        "objectives": objectives,
        "source": _source(doc.get("source")),
        "version": _version(doc.get("version")),
        **{
            field: _strip(doc.get(field))
            for field in (
                "created_at",
                "created_by",
                "updated_at",
                "updated_by",
                "reason",
            )
        },
        "history": history,
        "intent": intent if isinstance(intent := doc.get("intent"), dict) else {},
        "responsibilities": _strings(doc.get("responsibilities")),
    }


async def _save_document(key: str, error: str, **fields) -> None:
    try:
        await put_item(AGENT_OBJECTIVES_APP, key, **fields)
    except _CLIO_ERRORS as exc:
        raise UpstreamError(f"Clio failed to save {error}") from exc


def _event(
    version: int,
    action: str,
    at: str,
    by: str,
    source: str,
    profile_id: str,
    count: int,
    **extra,
) -> dict:
    return {
        "version": version,
        "action": action,
        "at": at,
        "by": by,
        "source": source,
        "profile_id": profile_id,
        "objective_count": count,
        "from_version": version - 1,
        "to_version": version,
        **extra,
    }


def _document(
    agent_id: str,
    role: dict,
    profile: str,
    objectives: list[dict],
    intent: dict,
    existing: dict | None = None,
    *,
    action: str = "",
    actor: str = "",
    reason: str = "",
) -> dict:
    prior = existing or {}
    version = prior.get("version", 0) + 1
    now = _timestamp() if action else ""
    source = objectives[0]["source"]
    history = prior.get("history", [])
    if action:
        history = [
            *history,
            _event(
                version,
                action,
                now,
                actor,
                source,
                profile,
                len(objectives),
                **({"reason": reason} if reason else {}),
            ),
        ]
    return {
        "agent_id": agent_id,
        "profile_id": profile,
        "role": role["role"],
        "objectives": objectives,
        "source": source,
        "version": version,
        "created_at": prior.get("created_at") or now,
        "created_by": prior.get("created_by") or actor,
        "updated_at": now,
        "updated_by": actor,
        "history": history,
        "intent": intent,
        "responsibilities": list(role["responsibilities"]),
        "reason": reason,
    }


def _response(
    agent_id: str,
    canonical: str,
    role: dict,
    profile: str,
    doc: dict,
    *,
    profile_data: dict | None = None,
    stored: bool = False,
    derived: bool = False,
) -> dict:
    items = [dict(item, profile=profile) for item in doc["objectives"]]
    intent = doc["intent"] or (
        intent_snapshot(profile_data) if profile_data is not None else {}
    )
    return {
        **doc,
        "agent_id": _strip(agent_id).lower(),
        "role_id": canonical,
        "agent_name": role["name"],
        "role": role["role"],
        "profile": profile,
        "profile_id": profile,
        "objectives": items,
        "items": items,
        "responsibilities": list(role["responsibilities"]),
        "intent": intent,
        "business_intent": intent,
        "stored": stored,
        "derived": derived,
    }


async def get_effective_objectives(agent_id: str, profile: str | None = None) -> dict:
    canonical, role = resolve_agent(agent_id)
    name, data = await resolve_profile(profile)
    profile_doc = await _load_doc(profile_key(canonical, name), canonical, name)
    role_doc = await _load_doc(role_key(canonical), canonical, "")
    docs = (profile_doc, role_doc)
    doc = next((doc for doc in docs if doc and doc["source"] == SOURCE_OVERRIDE), None)
    doc = doc or profile_doc or role_doc
    if doc is None:
        doc = _document(
            canonical,
            role,
            name,
            derive_objectives(canonical, data, profile_name=name),
            intent_snapshot(data),
        )
    return _response(agent_id, canonical, role, name, doc, profile_data=data)


get_agent_objectives = get_effective_objectives


async def set_objectives(
    agent_id: str,
    objectives: list | str | None = None,
    *,
    profile_id: str = "",
    profile: str | None = None,
    actor: str = "admin",
    reason: str = "",
) -> dict:
    canonical, role = resolve_agent(agent_id)
    name = _profile_name(profile) or _profile_name(profile_id)
    data = None
    if name:
        name, data = await resolve_profile(name)
    if isinstance(objectives, str):
        objectives = [objectives]
    if not isinstance(objectives, list) or not objectives:
        raise ValueError("at least one objective is required")
    items = []
    for item in objectives:
        entry = item if isinstance(item, dict) else {"text": item}
        text = _required(
            _strip(entry.get("text"))
            or _strip(entry.get("objective"))
            or entry.get("title"),
            "objective text",
        )
        items.append(_objective(entry, text, SOURCE_OVERRIDE, name))
    key = profile_key(canonical, name) if name else role_key(canonical)
    existing = await _load_doc(key, canonical, name)
    if existing is not None:
        intent = existing["intent"]
    else:
        intent = intent_snapshot(data) if data is not None else {}
    doc = _document(
        canonical,
        role,
        name,
        items,
        intent,
        existing,
        action="override",
        actor=_strip(actor) or "admin",
        reason=_strip(reason),
    )
    await _save_document(key, "agent objectives", **doc)
    return _response(agent_id, canonical, role, name, doc, stored=True)


set_agent_objectives = set_objectives


async def refresh_objectives(
    agent_id: str,
    profile: str | None = None,
    *,
    actor: str = ACTOR_SYSTEM,
    reason: str = "",
    force: bool = False,
) -> dict:
    canonical, role = resolve_agent(agent_id)
    name, data = await resolve_profile(profile)
    key = profile_key(canonical, name)
    existing = await _load_doc(key, canonical, name)
    if existing and existing["source"] == SOURCE_OVERRIDE and not force:
        return _response(agent_id, canonical, role, name, existing, profile_data=data)
    doc = _document(
        canonical,
        role,
        name,
        derive_objectives(canonical, data, profile_name=name),
        intent_snapshot(data),
        existing,
        action="refresh" if existing else "derived",
        actor=_strip(actor) or ACTOR_SYSTEM,
        reason=_strip(reason),
    )
    await _save_document(key, "derived agent objectives", **doc)
    return _response(agent_id, canonical, role, name, doc, stored=True, derived=True)


refresh_agent_objectives = derive_agent_objectives = refresh_objectives
