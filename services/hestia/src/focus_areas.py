import logging
from datetime import datetime, timezone

from clio_client import get_item, get_item_strict, put_item
from feature_classifier import CANONICAL_FEATURES
from scope_audit import record_focus_change

logger = logging.getLogger(__name__)

FOCUS_AREAS_APP = "oracle-focus"
FOCUS_AREAS_ID = "areas"
DEFAULT_FOCUS_PROFILE = "admin"
_CATALOG_FIELDS = ("focuses", "active", "features")
_SOURCES = ("migration", "manual", "derived", "")
_MARKETING_TERMS = (
    "marketing",
    "website",
    "web site",
    "portfolio",
    "consultancy",
    "positioning",
    "brand",
    "content",
    "seo",
    "conversion",
    "leads",
    "audience",
)
_PLATFORM_TERMS = (
    "admin",
    "platform",
    "console",
    "dashboard",
    "operator",
    "workflow",
    "microservice",
    "kubernetes",
    "k3s",
    "cluster",
    "infrastructure",
    "delivery visibility",
)
_CONTENT_TERMS = ("content", "blog", "article", "copywriting", "editorial")


def _profile_name(profile: str | None) -> str:
    return (profile or DEFAULT_FOCUS_PROFILE).strip().lower() or DEFAULT_FOCUS_PROFILE


def _validate_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("Focus name is required")
    if len(name) > 80:
        raise ValueError("Focus name is too long")
    return name


def _resolve_feature(feature: str | None) -> str | None:
    if feature is None or not feature.strip():
        return None
    for canonical in CANONICAL_FEATURES:
        if canonical.casefold() == feature.casefold():
            return canonical
    raise ValueError(
        f"Unknown feature '{feature}'; must be one of {CANONICAL_FEATURES}"
    )


def _strings(value) -> list[str]:
    return (
        [entry for entry in value if isinstance(entry, str)]
        if isinstance(value, list)
        else []
    )


def _string(value) -> str | None:
    return value if isinstance(value, str) else None


def _coerce_catalog(item: dict) -> dict:
    features = item.get("features")
    return {
        "focuses": _strings(item.get("focuses")),
        "active": _string(item.get("active")),
        "features": (
            {
                key: value
                for key, value in features.items()
                if isinstance(key, str) and (isinstance(value, str) or value is None)
            }
            if isinstance(features, dict)
            else {}
        ),
    }


def _coerce_store(item) -> dict:
    item = item if isinstance(item, dict) else {}
    profiles = {}
    if isinstance(item.get("profiles"), dict):
        for name, own in item["profiles"].items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(own, dict)
            ):
                continue
            source = own.get("source")
            profiles[_profile_name(name)] = {
                **_coerce_catalog(own),
                "source": source if source in _SOURCES else "",
                "updated_at": _string(own.get("updated_at")) or "",
            }
    version = item.get("version")
    return {
        **_coerce_catalog(item),
        "profiles": profiles,
        "version": version if type(version) is int and version >= 0 else 0,
        "updated_at": _string(item.get("updated_at")),
    }


def _catalog(state: dict) -> dict:
    return {key: state[key] for key in _CATALOG_FIELDS}


def _public_state(state: dict, profile: str) -> dict:
    own = state["profiles"].get(profile)
    inherited = not (own and own["focuses"])
    return {
        **_catalog(state if inherited else own),
        "profile": profile,
        "inherited": inherited,
        "version": state["version"],
        "updated_at": state["updated_at"],
        "fallback": _catalog(state),
    }


async def list_all_focus_states(*, strict: bool = False) -> dict:
    item = await (get_item_strict if strict else get_item)(
        FOCUS_AREAS_APP, FOCUS_AREAS_ID
    )
    return _coerce_store(item)


async def list_focus_areas(*, strict: bool = False, profile: str | None = None) -> dict:
    return _public_state(
        await list_all_focus_states(strict=strict), _profile_name(profile)
    )


async def _load_own(profile: str) -> tuple[dict, dict]:
    state = await list_all_focus_states(strict=True)
    return state, state["profiles"].get(profile) or _coerce_catalog({})


async def _save(
    state: dict,
    profile: str,
    *,
    actor: str,
    action: str,
    reason: str = "",
    updated_at: str | None = None,
) -> dict:
    state["version"] += 1
    state["updated_at"] = updated_at or datetime.now(timezone.utc).isoformat()
    own = state["profiles"][profile]
    own["updated_at"] = state["updated_at"]
    await put_item(FOCUS_AREAS_APP, FOCUS_AREAS_ID, **state)
    try:
        await record_focus_change(
            actor=actor,
            action=action,
            profile=profile,
            version=state["version"],
            focuses=own["focuses"],
            active=own["active"],
            reason=reason,
        )
    except Exception as exc:
        logger.error("focus audit failed for %s (%s): %s", profile, action, exc)
    return _public_state(state, profile)


async def _save_manual(
    state: dict, profile: str, own: dict, *, actor: str, action: str
) -> dict:
    state["profiles"][profile] = {**own, "source": "manual"}
    return await _save(state, profile, actor=actor, action=action)


def _match(focuses: list[str], name: str) -> str | None:
    return next(
        (focus for focus in focuses if focus.casefold() == name.casefold()), None
    )


async def add_focus_area(
    name: str,
    feature: str | None = None,
    *,
    profile: str | None = None,
    actor: str = "admin",
) -> dict:
    name = _validate_name(name)
    profile = _profile_name(profile)
    state, own = await _load_own(profile)
    if _match(own["focuses"] or state["focuses"], name) is not None:
        raise ValueError(f"Focus '{name}' already exists")
    own["features"][name] = _resolve_feature(feature)
    own["focuses"].append(name)
    own["active"] = own["active"] or name
    return await _save_manual(state, profile, own, actor=actor, action="focus_add")


async def activate_focus_area(
    name: str,
    feature: str | None = None,
    *,
    profile: str | None = None,
    actor: str = "admin",
) -> dict:
    name = _validate_name(name)
    resolved = _resolve_feature(feature)
    profile = _profile_name(profile)
    state, own = await _load_own(profile)
    canonical = _match(own["focuses"] or state["focuses"], name)
    if canonical is None:
        raise ValueError(f"Focus '{name}' does not exist")
    if not own["focuses"]:
        own["focuses"] = [canonical]
        own["features"] = {canonical: state["features"].get(canonical)}
    own["active"] = canonical
    if feature is not None:
        own["features"][canonical] = resolved
    return await _save_manual(state, profile, own, actor=actor, action="focus_activate")


async def get_active_focus_area(*, profile: str | None = None) -> str | None:
    return (await list_focus_areas(profile=profile))["active"]


async def get_active_focus_feature(
    focus: str | None = None, *, profile: str | None = None
) -> str | None:
    state = await list_focus_areas(profile=profile)
    return state["features"].get(focus or state["active"])


async def set_active_focus_area(
    name: str,
    feature: str | None = None,
    *,
    profile: str | None = None,
    actor: str = "admin",
) -> dict:
    name = _validate_name(name)
    resolved = _resolve_feature(feature)
    profile = _profile_name(profile)
    state, own = await _load_own(profile)
    canonical = _match(own["focuses"] or state["focuses"], name) or name
    if canonical not in own["focuses"]:
        own["focuses"].append(canonical)
    own["active"] = canonical
    if feature is not None:
        own["features"][canonical] = resolved
    return await _save_manual(state, profile, own, actor=actor, action="focus_set")


async def delete_focus_area(
    name: str, *, profile: str | None = None, actor: str = "admin"
) -> dict:
    name = _validate_name(name)
    profile = _profile_name(profile)
    state, own = await _load_own(profile)
    canonical = _match(own["focuses"], name)
    if canonical is None:
        if not own["focuses"] and _match(state["focuses"], name) is not None:
            raise ValueError(
                f"Focus '{name}' is inherited from the global fallback and cannot be deleted from profile '{profile}'"
            )
        raise ValueError(f"Focus '{name}' does not exist")
    own["focuses"] = [
        focus for focus in own["focuses"] if focus.casefold() != name.casefold()
    ]
    if (own["active"] or "").casefold() == name.casefold():
        own["active"] = None
    own["features"].pop(canonical, None)
    return await _save_manual(state, profile, own, actor=actor, action="focus_delete")


async def clear_active_focus(
    *, profile: str | None = None, actor: str = "admin"
) -> dict:
    profile = _profile_name(profile)
    state, own = await _load_own(profile)
    if not own["focuses"] and state["focuses"]:
        own = _coerce_catalog(state)
    own["active"] = None
    return await _save_manual(state, profile, own, actor=actor, action="focus_clear")


async def migrate_focus_store(
    *, actor: str = "migration", profile_names: list[str] | None = None
) -> dict:
    raw = await get_item(FOCUS_AREAS_APP, FOCUS_AREAS_ID)
    if raw is None:
        # A failed soft read must not turn into an overwrite of the existing store.
        raw = await get_item_strict(FOCUS_AREAS_APP, FOCUS_AREAS_ID)
    state = _coerce_store(raw)
    migrated = not (isinstance(raw, dict) and isinstance(raw.get("profiles"), dict))
    admin = DEFAULT_FOCUS_PROFILE
    if migrated:
        names = dict.fromkeys(
            _profile_name(name)
            for name in (
                admin,
                "completeautomate",
                "vimalmenon",
                *(profile_names or []),
            )
            if isinstance(name, str) and name.strip()
        )
        updated_at = datetime.now(timezone.utc).isoformat()
        state["profiles"] = {
            name: {
                **_coerce_catalog(state if name == admin else {}),
                "source": "migration",
                "updated_at": updated_at,
            }
            for name in names
        }
        await _save(
            state,
            admin,
            actor=actor,
            action="focus_migrate",
            reason="copied global focus list into admin profile",
            updated_at=updated_at,
        )
    return {
        "migrated": migrated,
        "version": state["version"],
        "profiles": state["profiles"],
        "fallback": _catalog(state),
        "admin_focuses": state["profiles"].get(admin, {}).get("focuses", []),
    }


def _intent_parts(profile: dict) -> tuple[list[str], list[str]]:
    intent = profile.get("business_intent")
    intent = intent if isinstance(intent, dict) else {}
    headings = [
        _string(intent.get(key)) or _string(intent.get(alias)) or ""
        for key, alias in (("what", "product"), ("audience", "audience"))
    ]
    objectives = (
        _strings(intent.get("goals"))
        + _strings(intent.get("metrics"))
        + _strings(intent.get("outcomes"))
    )
    return headings, [entry for entry in objectives if entry]


def derive_focus_areas(profile: dict) -> dict:
    headings, objectives = _intent_parts(profile)
    text = " ".join(
        [*headings, *objectives, *_strings(profile.get("in_scope"))]
    ).casefold()
    features: dict[str, str | None] = {}
    if any(term in text for term in _MARKETING_TERMS):
        features.update(Marketing="Marketing", SEO="SEO", Conversion=None)
    if any(term in text for term in _PLATFORM_TERMS):
        features["Platform"] = None
        if "observability" in text or "telemetry" in text:
            features["Observability"] = "Observability"
    if not features and any(term in text for term in _CONTENT_TERMS):
        features["Content Strategy"] = "Content Strategy"
    if not features:
        seen = set()
        for objective in objectives:
            name = objective.strip()[:80].rstrip()
            if name and name.casefold() not in seen:
                features[name] = None
                seen.add(name.casefold())
                if len(features) == 3:
                    break
    return {"focuses": list(features), "features": features}


async def derive_profile_focus(profile_name: str, *, actor: str = "oracle") -> dict:
    import scope_profiles

    name = _profile_name(profile_name)
    profile = await scope_profiles.get_profile(name)
    if profile is None:
        raise ValueError(f"profile {profile_name} not found")
    derived = derive_focus_areas(profile)
    state = await list_all_focus_states(strict=True)
    state["profiles"][name] = {
        **derived,
        "active": next(iter(derived["focuses"]), None),
        "source": "derived",
    }
    return await _save(
        state,
        name,
        actor=actor,
        action="focus_derive",
        reason="derived from business intent",
    )
