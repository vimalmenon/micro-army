"""Named snapshots of the Business Oracle scope."""

import copy
import difflib
import logging
from datetime import datetime, timezone

import scope_events
from clio_client import get_item, get_item_strict, put_item
from oracle_scope import get_scope, set_scope
from scope_audit import record_allocation_change, record_profile_change
from scope_profile_schema import (
    DEFAULT_BUSINESS_INTENT,
    ProfileValidationError,
    cross_field_list_errors,
    validate_allocations,
    validate_profile_payload,
)
from scope_simulation import canonical_diff_hash

from shared.profiles import DEFAULT_STORY_PROFILE, STORY_PROFILES

logger = logging.getLogger(__name__)

PROFILES_APP = "oracle-scope-profiles"
PROFILES_ID = "profiles"
DEFAULT_ALLOCATIONS = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
ALLOCATION_NAMES = tuple(DEFAULT_ALLOCATIONS)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _coerce_count(raw) -> int:
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, int) and raw >= 0:
        return raw
    if isinstance(raw, str) and raw.isdigit():
        return int(raw)
    return 0


def _coerce_business_intent(raw) -> dict:
    if not isinstance(raw, dict):
        return copy.deepcopy(DEFAULT_BUSINESS_INTENT)
    intent = {}
    for key, alias in (("what", "product"), ("audience", "audience")):
        value = raw.get(key)
        if value is None and alias != key:
            value = raw.get(alias)
        intent[key] = value if isinstance(value, str) else ""
    for key, alias in (("goals", "goals"), ("metrics", "outcomes")):
        value = raw.get(key)
        if value is None and alias != key:
            value = raw.get(alias)
        intent[key] = (
            [entry for entry in value if isinstance(entry, str)]
            if isinstance(value, list)
            else []
        )
    return intent


def _coerce(item: dict | None) -> dict:
    collection = {
        "profiles": {},
        "allocations": dict(DEFAULT_ALLOCATIONS),
        "allocations_stored": False,
        "active_profile": "default",
        "version": 0,
        "updated_at": None,
        "remits_version": 0,
    }
    if not isinstance(item, dict):
        return collection

    stored_profiles = item.get("profiles")
    if isinstance(stored_profiles, dict):
        for key, value in stored_profiles.items():
            if not isinstance(value, dict) or not isinstance(value.get("name"), str):
                continue
            profile = {
                "name": value["name"],
                "label": (
                    value.get("label", "")
                    if isinstance(value.get("label", ""), str)
                    else ""
                ),
                "scope_text": (
                    value.get("scope_text", "")
                    if isinstance(value.get("scope_text", ""), str)
                    else ""
                ),
                "in_scope": (
                    [entry for entry in value["in_scope"] if isinstance(entry, str)]
                    if isinstance(value.get("in_scope"), list)
                    else []
                ),
                "out_of_scope": (
                    [entry for entry in value["out_of_scope"] if isinstance(entry, str)]
                    if isinstance(value.get("out_of_scope"), list)
                    else []
                ),
                "business_intent": _coerce_business_intent(
                    value.get("business_intent")
                ),
                "created_at": (
                    value.get("created_at", "")
                    if isinstance(value.get("created_at", ""), str)
                    else ""
                ),
                "updated_at": (
                    value.get("updated_at", "")
                    if isinstance(value.get("updated_at", ""), str)
                    else ""
                ),
                "source_profile_id": (
                    value.get("source_profile_id")
                    if isinstance(value.get("source_profile_id"), str)
                    else None
                ),
                "last_applied_at": (
                    value.get("last_applied_at")
                    if isinstance(value.get("last_applied_at"), str)
                    else None
                ),
                "last_applied_by": (
                    value.get("last_applied_by")
                    if isinstance(value.get("last_applied_by"), str)
                    else None
                ),
                "oracle_query_count": _coerce_count(value.get("oracle_query_count")),
                "po_pick_count": _coerce_count(value.get("po_pick_count")),
            }
            for field in ("focus", "focus_feature"):
                if field in value:
                    profile[field] = (
                        value[field] if isinstance(value[field], str) else None
                    )
            collection["profiles"][key] = profile

    if isinstance(item.get("active_profile"), str) and item["active_profile"]:
        collection["active_profile"] = item["active_profile"]

    version = item.get("version")
    if isinstance(version, bool):
        version = None
    elif isinstance(version, str):
        try:
            version = int(version)
        except ValueError:
            version = None
    if isinstance(version, int) and version >= 0:
        collection["version"] = version

    if isinstance(item.get("updated_at"), str) or item.get("updated_at") is None:
        collection["updated_at"] = item.get("updated_at")
    collection["remits_version"] = _coerce_count(item.get("remits_version"))

    stored_allocations = item.get("allocations")
    if isinstance(stored_allocations, dict):
        collection["allocations_stored"] = True
        for name in ALLOCATION_NAMES:
            value = stored_allocations.get(name)
            if isinstance(value, bool):
                continue
            if isinstance(value, str):
                try:
                    value = int(value)
                except ValueError:
                    continue
            if isinstance(value, int) and 0 <= value <= 100:
                collection["allocations"][name] = value

    return collection


class ProfileVersionConflict(ValueError):
    def __init__(self, expected: int, actual: int):
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"profile version conflict: expected {expected}, current is {actual}"
        )


class ActivationConfirmationRequired(ValueError):
    def __init__(self, preview: dict, message: str | None = None, stale: bool = False):
        self.preview = preview
        self.stale = stale
        if message is None:
            message = (
                "scope or profile changed since preview; review the updated diff "
                "and confirm again"
                if stale
                else f"explicit confirmation is required to activate profile "
                f"'{preview['profile']}'"
            )
        super().__init__(message)


def requires_activation_confirmation(name: str) -> bool:
    return name != ADMIN_PROFILE_NAME


def _build_activation_diff(current_scope: dict, profile: dict) -> dict:
    scope_text_changed = current_scope["scope_text"] != profile["scope_text"]
    in_scope_added = [
        x for x in profile["in_scope"] if x not in current_scope["in_scope"]
    ]
    in_scope_removed = [
        x for x in current_scope["in_scope"] if x not in profile["in_scope"]
    ]
    out_of_scope_added = [
        x for x in profile["out_of_scope"] if x not in current_scope["out_of_scope"]
    ]
    out_of_scope_removed = [
        x for x in current_scope["out_of_scope"] if x not in profile["out_of_scope"]
    ]
    return {
        "changed": scope_text_changed
        or any(
            (
                in_scope_added,
                in_scope_removed,
                out_of_scope_added,
                out_of_scope_removed,
            )
        ),
        "scope_text_changed": scope_text_changed,
        "scope_text_unified": "\n".join(
            difflib.unified_diff(
                current_scope["scope_text"].splitlines(),
                profile["scope_text"].splitlines(),
                fromfile="current",
                tofile="proposed",
                lineterm="",
            )
        )
        or "",
        "in_scope_added": in_scope_added,
        "in_scope_removed": in_scope_removed,
        "out_of_scope_added": out_of_scope_added,
        "out_of_scope_removed": out_of_scope_removed,
    }


def _activation_preview_payload(collection: dict, profile: dict, scope: dict) -> dict:
    current_scope = {
        "scope_text": scope["scope_text"],
        "in_scope": list(scope["in_scope"]),
        "out_of_scope": list(scope["out_of_scope"]),
    }
    proposed_scope = {
        "scope_text": profile["scope_text"],
        "in_scope": list(profile["in_scope"]),
        "out_of_scope": list(profile["out_of_scope"]),
    }
    return {
        "profile": profile["name"],
        "label": profile.get("label") or profile["name"],
        "requires_confirmation": requires_activation_confirmation(profile["name"]),
        "already_active": collection["active_profile"] == profile["name"],
        "current_version": int(scope["version"]),
        "current_scope": current_scope,
        "proposed_scope": proposed_scope,
        "diff": _build_activation_diff(current_scope, proposed_scope),
        "diff_hash": canonical_diff_hash(
            profile["scope_text"],
            profile["in_scope"],
            profile["out_of_scope"],
            scope["version"],
        ),
    }


async def preview_profile_activation(name: str) -> dict:
    collection = await _load_collection()
    profile = collection["profiles"].get(name)
    if profile is None:
        raise ValueError(f"profile {name} not found")
    if not profile["scope_text"].strip():
        raise ValueError(f"cannot activate profile '{name}': scope_text is empty")
    if not profile["in_scope"]:
        raise ValueError(f"cannot activate profile '{name}': in_scope is empty")
    scope = await get_scope()
    return _activation_preview_payload(collection, profile, scope)


async def _load_collection(*, strict: bool = False, bootstrap: bool = True) -> dict:
    item = await (get_item_strict if strict else get_item)(PROFILES_APP, PROFILES_ID)
    collection = _coerce(item)
    if not bootstrap:
        active = item.get("active_profile") if isinstance(item, dict) else None
        collection["active_profile"] = (
            active if isinstance(active, str) and active else None
        )
        return collection
    if not collection["profiles"]:
        scope = await get_scope()
        now = _now()
        collection["profiles"]["default"] = {
            "name": "default",
            "label": "Default scope",
            "scope_text": scope["scope_text"],
            "in_scope": list(scope["in_scope"]),
            "out_of_scope": list(scope["out_of_scope"]),
            "business_intent": copy.deepcopy(DEFAULT_BUSINESS_INTENT),
            "created_at": now,
            "updated_at": now,
        }
        collection["active_profile"] = "default"
        collection = await _save_collection(collection)
    return collection


async def _save_collection(
    collection: dict, expected_version: int | None = None
) -> dict:
    if expected_version is not None and int(expected_version) != int(
        collection["version"]
    ):
        raise ProfileVersionConflict(int(expected_version), int(collection["version"]))

    collection["version"] = int(collection["version"]) + 1
    collection["updated_at"] = _now()
    persisted = await put_item(
        PROFILES_APP,
        PROFILES_ID,
        profiles=collection["profiles"],
        allocations=collection["allocations"],
        active_profile=collection["active_profile"],
        version=collection["version"],
        updated_at=collection["updated_at"],
        remits_version=collection.get("remits_version", 0),
    )
    return _coerce(persisted)


async def list_profiles(*, strict: bool = False) -> list[dict]:
    return list((await _load_collection(strict=strict))["profiles"].values())


async def get_active_profile() -> str:
    return (await _load_collection())["active_profile"]


async def get_active_story_profile() -> str:
    """Return the active scope profile for story labels, fail-soft to admin."""
    try:
        active = await get_active_profile()
    except Exception as exc:
        logger.warning(
            "story profile: active scope profile lookup failed; falling back to %s: %s",
            DEFAULT_STORY_PROFILE,
            exc,
        )
        return DEFAULT_STORY_PROFILE
    name = active.strip() if isinstance(active, str) else ""
    if name not in STORY_PROFILES:
        logger.warning(
            "story profile: active scope profile %r is not a usable story profile; "
            "falling back to %s",
            active,
            DEFAULT_STORY_PROFILE,
        )
        return DEFAULT_STORY_PROFILE
    return name


async def get_profile(name: str) -> dict | None:
    return (await _load_collection())["profiles"].get(name)


class UnknownScopeProfileError(ValueError):
    """The requested scope profile does not exist."""


def _focus_context(profile_name: str, profile: dict) -> dict:
    in_scope = list(profile.get("in_scope", []))
    out_of_scope = list(profile.get("out_of_scope", []))
    stored_focus = profile.get("focus")
    focus = stored_focus.strip() if isinstance(stored_focus, str) else ""
    if not focus:
        for entry in in_scope + out_of_scope:
            if entry.casefold().startswith("focus:"):
                focus = entry.split(":", 1)[1].strip()
                if focus:
                    break
    return {
        "profile": profile_name,
        "exists": True,
        "label": profile.get("label", ""),
        "scope_text": profile.get("scope_text", ""),
        "in_scope": in_scope,
        "out_of_scope": out_of_scope,
        "focus": focus or None,
        "focus_feature": profile.get("focus_feature") or None,
    }


async def get_profile_focus(profile: str) -> dict:
    """Return the scope/focus context for one named profile, or raise if unknown."""
    if not isinstance(profile, str) or not (name := profile.strip()):
        raise ValueError("profile name is required")
    collection = await _load_collection(strict=True, bootstrap=False)
    doc = collection["profiles"].get(name)
    if doc is None:
        raise UnknownScopeProfileError(f"unknown profile '{name}'")
    return _focus_context(name, doc)


async def get_active_profile_focus() -> dict:
    context = {
        "profile": None,
        "exists": False,
        "label": "",
        "scope_text": "",
        "in_scope": [],
        "out_of_scope": [],
        "focus": None,
        "focus_feature": None,
    }
    try:
        collection = await _load_collection(strict=True, bootstrap=False)
        active = collection["active_profile"]
        context["profile"] = active or None
        profile = collection["profiles"].get(active) if active else None
        if profile is not None:
            context.update(_focus_context(active, profile))
    except Exception as exc:
        logger.warning("failed to load active profile focus: %s", exc)
    return context


async def set_profile_focus(
    profile: str, focus: str, feature: str | None = None
) -> dict:
    if not isinstance(profile, str) or not (profile := profile.strip()):
        raise ValueError("profile name is required")
    if not isinstance(focus, str) or not (focus := focus.strip()):
        raise ValueError("profile focus is required")

    collection = await _load_collection(strict=True, bootstrap=False)
    target = collection["profiles"].get(profile)
    if target is None:
        raise ValueError(f"profile {profile} not found")
    target.update(focus=focus, focus_feature=feature, updated_at=_now())
    await _save_collection(collection)
    return target.copy()


async def create_profile(
    name: str,
    label: str = "",
    scope_text: str | None = None,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    business_intent: dict | None = None,
) -> dict:
    payload = validate_profile_payload(
        {
            "name": name,
            "label": label,
            "scope_text": scope_text,
            "in_scope": in_scope,
            "out_of_scope": out_of_scope,
            **(
                {"business_intent": business_intent}
                if business_intent is not None
                else {}
            ),
        },
        mode="create",
    )
    name = payload["name"]
    label = payload.get("label", "")
    scope_text = payload.get("scope_text")
    in_scope = payload.get("in_scope")
    out_of_scope = payload.get("out_of_scope")

    collection = await _load_collection()
    if name in collection["profiles"]:
        raise ValueError(f"profile {name} already exists")

    if scope_text is None or in_scope is None or out_of_scope is None:
        scope = await get_scope()
        if scope_text is None:
            scope_text = scope["scope_text"]
        if in_scope is None:
            in_scope = list(scope["in_scope"])
        if out_of_scope is None:
            out_of_scope = list(scope["out_of_scope"])

    overlap = cross_field_list_errors(in_scope, out_of_scope)
    if overlap:
        raise ProfileValidationError(overlap)

    now = _now()
    profile = {
        "name": name,
        "label": label,
        "scope_text": scope_text,
        "in_scope": [] if in_scope is None else list(in_scope),
        "out_of_scope": [] if out_of_scope is None else list(out_of_scope),
        "business_intent": payload.get("business_intent")
        or copy.deepcopy(DEFAULT_BUSINESS_INTENT),
        "focus": None,
        "focus_feature": None,
        "created_at": now,
        "updated_at": now,
        "last_applied_at": None,
        "last_applied_by": None,
        "oracle_query_count": 0,
        "po_pick_count": 0,
    }
    collection["profiles"][name] = profile
    await _save_collection(collection)
    return profile


async def clone_profile(
    source_name: str,
    new_name: str,
    label: str = "",
    actor: str = "admin",
) -> dict:
    """Deep-copy an existing profile into a new one under a unique name.

    Guardrails: never mutates the source profile or active_profile; the new
    profile's scope inputs are independent copies. Audits the clone with the
    source profile ID (fail-soft).
    """
    payload = validate_profile_payload({"name": new_name, "label": label}, mode="clone")
    new_name = payload["name"]
    label = payload.get("label", "")

    collection = await _load_collection()
    source = collection["profiles"].get(source_name)
    if source is None:
        raise ValueError(f"profile {source_name} not found")
    if new_name in collection["profiles"]:
        raise ValueError(f"profile {new_name} already exists")

    now = _now()
    profile = {
        "name": new_name,
        "label": label if label else source.get("label", ""),
        "scope_text": source.get("scope_text", ""),
        "in_scope": list(source.get("in_scope", [])),
        "out_of_scope": list(source.get("out_of_scope", [])),
        "business_intent": copy.deepcopy(source["business_intent"]),
        "created_at": now,
        "updated_at": now,
        "source_profile_id": source_name,
        "last_applied_at": None,
        "last_applied_by": None,
        "oracle_query_count": 0,
        "po_pick_count": 0,
    }
    collection["profiles"][new_name] = profile
    await _save_collection(collection)
    try:
        await record_profile_change(
            actor=actor,
            action="clone",
            profile=new_name,
            source_profile_id=source_name,
        )
    except Exception as exc:  # audit is best-effort; the clone already persisted
        logger.error("profile clone audit write failed: %s", exc)
    return profile


async def update_profile(
    name: str,
    label: str | None = None,
    scope_text: str | None = None,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    expected_version: int | None = None,
    business_intent: dict | None = None,
    actor: str = "admin",
) -> dict:
    """Update provided fields, replacing business intent as a whole when supplied."""
    collection = await _load_collection()
    from_version = int(collection.get("version", 0))
    profile = collection["profiles"].get(name)
    if profile is None:
        raise ValueError(f"profile {name} not found")

    payload = validate_profile_payload(
        {
            "label": label,
            "scope_text": scope_text,
            "in_scope": in_scope,
            "out_of_scope": out_of_scope,
            "expected_version": expected_version,
            **(
                {"business_intent": business_intent}
                if business_intent is not None
                else {}
            ),
        },
        mode="update",
    )
    if "label" in payload:
        profile["label"] = payload["label"]
    if "scope_text" in payload:
        profile["scope_text"] = payload["scope_text"]
    if "in_scope" in payload:
        profile["in_scope"] = list(payload["in_scope"])
    if "out_of_scope" in payload:
        profile["out_of_scope"] = list(payload["out_of_scope"])
    if "business_intent" in payload:
        profile["business_intent"] = copy.deepcopy(payload["business_intent"])
    if "expected_version" in payload:
        expected_version = payload["expected_version"]

    overlap = cross_field_list_errors(
        profile.get("in_scope", []), profile.get("out_of_scope", [])
    )
    if overlap:
        raise ProfileValidationError(overlap)

    profile["updated_at"] = _now()
    await _save_collection(collection, expected_version=expected_version)
    to_version = int(collection.get("version", from_version + 1))
    try:
        await record_profile_change(
            actor=actor,
            action="edit",
            profile=name,
            source_profile_id=profile.get("source_profile_id"),
            from_version=from_version,
            to_version=to_version,
        )
    except Exception as exc:  # audit is best-effort; the edit already persisted
        logger.error("profile edit audit write failed: %s", exc)
    changed_fields = [
        field
        for field in (
            "label",
            "scope_text",
            "in_scope",
            "out_of_scope",
            "business_intent",
        )
        if field in payload
    ]
    try:
        await scope_events.emit_scope_change(
            profile=name,
            scope_kind="profile",
            from_version=from_version,
            to_version=to_version,
            action="profile_updated",
            actor=actor,
            changed_fields=changed_fields,
            scope_snapshot={
                "scope_text": profile.get("scope_text", ""),
                "in_scope": profile.get("in_scope", []),
                "out_of_scope": profile.get("out_of_scope", []),
            },
        )
    except Exception as exc:  # event emission is best-effort; edit already persisted
        logger.error("profile update event emission failed: %s", exc)
    return profile


async def delete_profile(name: str) -> dict:
    collection = await _load_collection()
    if name not in collection["profiles"]:
        raise ValueError(f"profile {name} not found")
    if collection["active_profile"] == name:
        raise ValueError("cannot delete the active profile")
    if len(collection["profiles"]) <= 1:
        raise ValueError("cannot delete the last remaining profile")

    del collection["profiles"][name]
    await _save_collection(collection)
    return {"deleted": name}


async def activate_profile(
    name: str,
    confirmed: bool = False,
    diff_hash: str | None = None,
    actor: str = "admin",
) -> dict:
    collection = await _load_collection()
    profile = collection["profiles"].get(name)
    if profile is None:
        raise ValueError(f"profile {name} not found")

    if not profile["scope_text"].strip():
        raise ValueError(f"cannot activate profile '{name}': scope_text is empty")
    if not profile["in_scope"]:
        raise ValueError(f"cannot activate profile '{name}': in_scope is empty")
    if collection["active_profile"] == name:
        scope = await get_scope()
        return {
            "active_profile": name,
            "profile": profile,
            "scope_version": scope["version"],
        }

    if requires_activation_confirmation(name):
        scope = await get_scope()
        preview = _activation_preview_payload(collection, profile, scope)
        if not confirmed:
            raise ActivationConfirmationRequired(preview)
        if not diff_hash or diff_hash != preview["diff_hash"]:
            raise ActivationConfirmationRequired(preview, stale=True)

    new_scope = await set_scope(
        profile["scope_text"],
        profile["in_scope"],
        profile["out_of_scope"],
        updated_by=f"activate:{name}",
        validate=False,
    )
    previous_active = collection["active_profile"]
    collection["active_profile"] = name
    profile["last_applied_at"] = _now()
    profile["last_applied_by"] = actor
    await _save_collection(collection)
    try:
        await scope_events.emit_scope_change(
            profile=name,
            scope_kind="profile",
            from_version=0,
            to_version=int(new_scope.get("version") or 0),
            action="profile_activated",
            actor=actor,
            reason=f"activated profile {name} (was {previous_active})",
            changed_fields=["active_profile", "scope"],
            scope_snapshot={
                "scope_text": profile.get("scope_text", ""),
                "in_scope": profile.get("in_scope", []),
                "out_of_scope": profile.get("out_of_scope", []),
            },
        )
    except Exception as exc:  # event emission is best-effort; activation persisted
        logger.error("profile activation event emission failed: %s", exc)
    return {
        "active_profile": name,
        "profile": profile,
        "scope_version": new_scope["version"],
    }


DEFAULT_PROFILE_NAME = "default"
ADMIN_PROFILE_NAME = "admin"
PROFILE_REMITS_VERSION = 1
PROFILE_REMITS_ACTOR = "migration"
PROFILE_REMITS: dict[str, dict] = {
    "completeautomate": {
        "scope_text": (
            "The Business Oracle covers the completeautomate.com marketing website "
            "for Complete Automate's AI automation consultancy services — positioning, "
            "service and offer descriptions, case studies, content, SEO, lead "
            "generation and conversion paths. Out of scope: the admin console, "
            "microservices, Kubernetes (Olympus k3s) cluster, vimalmenon.com personal "
            "portfolio, personal matters, finance, HR/hiring."
        ),
        "business_intent": {
            "what": (
                "Marketing website for Complete Automate's AI automation consultancy "
                "and services (completeautomate.com)"
            ),
            "audience": (
                "Prospective clients and teams evaluating AI automation and "
                "consultancy services"
            ),
            "goals": [
                "Grow qualified inbound leads for AI automation consultancy services",
                "Clarify positioning and service descriptions for AI automation offerings",
                "Improve SEO, content and conversion paths across service and landing pages",
            ],
            "metrics": [
                "Qualified enquiries and booked consultations",
                "Organic search traffic and rankings for service pages",
                "Landing page and service page conversion rate",
            ],
        },
    },
    "vimalmenon": {
        "scope_text": (
            "The Business Oracle covers the vimalmenon.com personal portfolio website "
            "for Vimal Menon — personal brand, professional experience, project "
            "showcases, writing, contact and hiring paths. Out of scope: the admin "
            "console, microservices, Kubernetes (Olympus k3s) cluster, "
            "completeautomate.com marketing site, personal matters, finance, HR/hiring."
        ),
        "business_intent": {
            "what": "Personal portfolio website for Vimal Menon (vimalmenon.com)",
            "audience": (
                "Hiring managers, prospective clients, collaborators and professional peers"
            ),
            "goals": [
                "Showcase projects, experience and technical expertise",
                "Strengthen professional presentation and personal brand",
                "Make contact, hiring and collaboration paths clear",
            ],
            "metrics": [
                "Inbound professional opportunities and enquiries",
                "Portfolio project engagement and views",
                "Contact and collaboration conversion rate",
            ],
        },
    },
    "admin": {
        "scope_text": (
            "The Business Oracle covers the Complete Automate admin console, its "
            "supporting microservices (including Hestia, Sophia, Clio and related "
            "services), the Olympus k3s cluster and overall platform maturity — "
            "reliability, observability, security, delivery automation and internal "
            "operations. Out of scope: the completeautomate.com marketing website, "
            "the vimalmenon.com personal portfolio site, personal matters, finance, "
            "HR/hiring."
        ),
        "business_intent": {
            "what": (
                "Complete Automate admin console, supporting microservices and the "
                "Olympus k3s platform"
            ),
            "audience": "Product owner, platform engineers and internal operators",
            "goals": [
                "Raise platform maturity across reliability, security and observability",
                "Improve admin workflows and delivery visibility across microservices",
                "Operate and evolve the Olympus k3s cluster efficiently",
            ],
            "metrics": [
                "Service availability and SLO attainment",
                "Deployment frequency and lead time for platform changes",
                "Incident count and mean time to recovery",
            ],
        },
    },
}
DEFAULT_ADMIN_BUSINESS_INTENT = copy.deepcopy(
    PROFILE_REMITS["admin"]["business_intent"]
)

SEED_PROFILES: list[dict] = [
    {
        "name": "completeautomate",
        "label": "Complete Automate",
        "business_intent": copy.deepcopy(
            PROFILE_REMITS["completeautomate"]["business_intent"]
        ),
        "scope_text": PROFILE_REMITS["completeautomate"]["scope_text"],
        "in_scope": [
            "completeautomate.com AI automation consultancy marketing site",
            "content",
            "positioning",
            "service descriptions",
            "SEO",
            "lead generation",
            "conversion paths",
        ],
        "out_of_scope": [
            "admin console",
            "microservices",
            "Kubernetes (Olympus k3s) cluster",
            "vimalmenon.com personal portfolio",
            "personal matters",
            "finance",
            "HR/hiring",
        ],
    },
    {
        "name": "vimalmenon",
        "label": "Vimal Menon",
        "business_intent": copy.deepcopy(
            PROFILE_REMITS["vimalmenon"]["business_intent"]
        ),
        "scope_text": PROFILE_REMITS["vimalmenon"]["scope_text"],
        "in_scope": [
            "vimalmenon.com personal portfolio site",
            "personal brand",
            "professional experience",
            "project showcases",
            "writing",
            "contact and hiring paths",
        ],
        "out_of_scope": [
            "admin console",
            "microservices",
            "Kubernetes (Olympus k3s) cluster",
            "completeautomate.com marketing site",
            "personal matters",
            "finance",
            "HR/hiring",
        ],
    },
]


async def rename_profile(old_name: str, new_name: str) -> str | None:
    """Rename a profile, preserving scope_text/in_scope/out_of_scope byte-identically.

    Idempotent: returns None when old_name is already absent.
    """
    collection = await _load_collection()
    profiles = collection["profiles"]
    if old_name not in profiles:
        return None
    if new_name in profiles:
        del profiles[old_name]
    else:
        profile = profiles.pop(old_name)
        profile["name"] = new_name
        profiles[new_name] = profile
    if collection["active_profile"] == old_name:
        collection["active_profile"] = new_name
    await _save_collection(collection)
    return new_name


async def apply_profile_remits(actor: str = PROFILE_REMITS_ACTOR) -> dict:
    """Apply canonical scope_text/business_intent remits once via versioned edits.

    Updates go through update_profile so each change bumps the collection version
    and writes a profile audit/timeline entry. A remits_version marker makes the
    migration one-time; later custom edits to the profiles are preserved.
    """
    collection = await _load_collection()
    current_remits = int(collection.get("remits_version", 0))
    if current_remits >= PROFILE_REMITS_VERSION:
        return {
            "applied": [],
            "skipped": sorted(PROFILE_REMITS),
            "version": current_remits,
        }
    applied: list[str] = []
    skipped: list[str] = []
    for name in ("completeautomate", "vimalmenon", "admin"):
        remit = PROFILE_REMITS[name]
        profile = collection["profiles"].get(name)
        if profile is None:
            skipped.append(name)
            continue
        current_intent = _coerce_business_intent(profile.get("business_intent"))
        target_intent = _coerce_business_intent(remit["business_intent"])
        if (
            profile.get("scope_text", "").strip() == remit["scope_text"].strip()
            and current_intent == target_intent
        ):
            skipped.append(name)
            continue
        await update_profile(
            name,
            scope_text=remit["scope_text"],
            business_intent=copy.deepcopy(remit["business_intent"]),
            actor=actor,
        )
        applied.append(name)
    collection = await _load_collection()
    if int(collection.get("remits_version", 0)) < PROFILE_REMITS_VERSION:
        collection["remits_version"] = PROFILE_REMITS_VERSION
        await _save_collection(collection)
    return {
        "applied": applied,
        "skipped": skipped,
        "version": PROFILE_REMITS_VERSION,
    }


async def seed_scope_profiles() -> dict:
    """Seed the three named Oracle scope profiles and apply their remits. Idempotent.

    Renames 'default' -> 'admin' (byte-identical scope), creates 'completeautomate'
    and 'vimalmenon' if missing, then applies the canonical scope_text and
    business_intent remits through update_profile (version bump + audit entry).
    """
    renamed = await rename_profile(DEFAULT_PROFILE_NAME, ADMIN_PROFILE_NAME)
    created: list[str] = []
    for seed in SEED_PROFILES:
        if await get_profile(seed["name"]) is not None:
            continue
        await create_profile(
            seed["name"],
            label=seed["label"],
            scope_text=seed["scope_text"],
            in_scope=seed["in_scope"],
            out_of_scope=seed["out_of_scope"],
            business_intent=seed["business_intent"],
        )
        created.append(seed["name"])
    remits = await apply_profile_remits()
    return {"renamed": renamed, "created": created, "remitted": remits["applied"]}


def _validate_allocations(allocations: dict, current: dict | None = None) -> dict:
    """Validate a full allocations map; raise ProfileValidationError on failure."""
    return validate_allocations(allocations, current=current, names=ALLOCATION_NAMES)


async def get_allocations() -> dict:
    """Return the current per-profile allocations (defaults when absent)."""
    return dict((await _load_collection())["allocations"])


async def get_stored_allocations() -> dict | None:
    """Return persisted allocations without bootstrapping the collection."""
    collection = _coerce(await get_item(PROFILES_APP, PROFILES_ID))
    if not collection["allocations_stored"]:
        return None
    return dict(collection["allocations"])


async def set_allocations(allocations: dict, actor: str = "admin") -> dict:
    """Validate + persist per-profile allocations, auditing successful changes.

    Guardrails: does NOT call oracle_scope.set_scope and does NOT modify
    active_profile or any profile's scope_text/in_scope/out_of_scope.
    Rejected writes raise ValueError and emit no audit entry.
    """
    collection = await _load_collection()
    old = dict(collection["allocations"])
    current = old if collection.get("allocations_stored") else None
    normalized = _validate_allocations(allocations, current=current)
    if old == normalized:
        return dict(normalized)
    collection["allocations"] = normalized
    await _save_collection(collection)
    await record_allocation_change(
        actor=actor,
        old_allocations=old,
        new_allocations=dict(normalized),
    )
    return dict(normalized)


USAGE_KINDS = {"oracle_query": "oracle_query_count", "po_pick": "po_pick_count"}


def _increment_usage(collection: dict, name: str, field: str) -> None:
    """Increment a usage counter on a profile within an already-loaded collection."""
    profile = collection["profiles"].get(name)
    if profile is None:
        return
    profile[field] = int(profile.get(field) or 0) + 1


async def record_profile_usage(name: str, usage_kind: str) -> dict:
    """Increment a usage counter on a named scope profile (fail-soft).

    usage_kind is "oracle_query" or "po_pick". Returns the updated profile dict,
    or {} when the profile is missing or persistence fails.
    """
    field = USAGE_KINDS.get(usage_kind)
    if field is None:
        raise ValueError(f"unknown usage kind: {usage_kind}")
    try:
        collection = await _load_collection()
    except Exception as exc:  # fail-soft
        logger.error("scope profile usage load failed: %s", exc)
        return {}
    _increment_usage(collection, name, field)
    try:
        await _save_collection(collection)
    except Exception as exc:  # fail-soft
        logger.error("scope profile usage save failed: %s", exc)
    return collection["profiles"].get(name, {})


async def record_active_profile_usage(usage_kind: str) -> dict:
    """Increment a usage counter on the currently-active profile (fail-soft, single load)."""
    field = USAGE_KINDS.get(usage_kind)
    if field is None:
        raise ValueError(f"unknown usage kind: {usage_kind}")
    try:
        collection = await _load_collection()
    except Exception as exc:  # fail-soft
        logger.error("scope profile usage load failed: %s", exc)
        return {}
    name = collection.get("active_profile")
    if not name:
        return {}
    _increment_usage(collection, name, field)
    try:
        await _save_collection(collection)
    except Exception as exc:  # fail-soft
        logger.error("scope profile usage save failed: %s", exc)
    return collection["profiles"].get(name, {})
