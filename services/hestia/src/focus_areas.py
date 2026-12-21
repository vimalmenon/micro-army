from clio_client import get_item, get_item_strict, put_item
from feature_classifier import CANONICAL_FEATURES

FOCUS_AREAS_APP = "oracle-focus"
FOCUS_AREAS_ID = "areas"


def _resolve_feature(feature: str | None) -> str | None:
    if feature is None or not feature.strip():
        return None
    for canonical in CANONICAL_FEATURES:
        if canonical.casefold() == feature.casefold():
            return canonical
    raise ValueError(
        f"Unknown feature '{feature}'; must be one of {CANONICAL_FEATURES}"
    )


async def list_focus_areas(*, strict: bool = False) -> dict:
    item = await (get_item_strict if strict else get_item)(
        FOCUS_AREAS_APP, FOCUS_AREAS_ID
    )
    if not item:
        return {"focuses": [], "active": None, "features": {}}

    focuses = item.get("focuses", [])
    active = item.get("active")
    stored_features = item.get("features", {})
    features = (
        {
            key: value
            for key, value in stored_features.items()
            if isinstance(key, str) and (isinstance(value, str) or value is None)
        }
        if isinstance(stored_features, dict)
        else {}
    )
    return {
        "focuses": (
            [focus for focus in focuses if isinstance(focus, str)]
            if isinstance(focuses, list)
            else []
        ),
        "active": active if isinstance(active, str) else None,
        "features": features,
    }


async def add_focus_area(name: str, feature: str | None = None) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Focus name is required")
    if len(name) > 80:
        raise ValueError("Focus name is too long")
    resolved = _resolve_feature(feature)

    state = await list_focus_areas()
    if any(focus.lower() == name.lower() for focus in state["focuses"]):
        raise ValueError(f"Focus '{name}' already exists")

    focuses = [*state["focuses"], name]
    active = state["active"] or name
    features = {**state["features"], name: resolved}
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=focuses,
        active=active,
        features=features,
    )
    return {"focuses": focuses, "active": active, "features": features}


async def activate_focus_area(name: str, feature: str | None = None) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Focus name is required")
    resolved = _resolve_feature(feature)

    state = await list_focus_areas()
    canonical_name = next(
        (focus for focus in state["focuses"] if focus.lower() == name.lower()),
        None,
    )
    if canonical_name is None:
        raise ValueError(f"Focus '{name}' does not exist")

    features = dict(state["features"])
    if feature is not None:
        features[canonical_name] = resolved
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=state["focuses"],
        active=canonical_name,
        features=features,
    )
    return {
        "focuses": state["focuses"],
        "active": canonical_name,
        "features": features,
    }


async def get_active_focus_area() -> str | None:
    """Return the active focus area name, or None if none is set."""
    return (await list_focus_areas())["active"]


async def get_active_focus_feature(focus: str | None = None) -> str | None:
    """Return the explicit feature for the supplied or currently active focus."""
    state = await list_focus_areas()
    return state["features"].get(focus or state["active"])


async def set_active_focus_area(name: str, feature: str | None = None) -> dict:
    """Activate a focus area, adding it to the list if not already present (case-insensitive)."""
    name = name.strip()
    if not name:
        raise ValueError("Focus name is required")
    resolved = _resolve_feature(feature)

    state = await list_focus_areas()
    canonical = next(
        (focus for focus in state["focuses"] if focus.lower() == name.lower()),
        None,
    )
    if canonical is None:
        canonical = name
        focuses = [*state["focuses"], name]
    else:
        focuses = state["focuses"]

    features = dict(state["features"])
    if feature is not None:
        features[canonical] = resolved
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=focuses,
        active=canonical,
        features=features,
    )
    return {"focuses": focuses, "active": canonical, "features": features}


async def delete_focus_area(name: str) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Focus name is required")

    state = await list_focus_areas()
    canonical_name = next(
        (focus for focus in state["focuses"] if focus.lower() == name.lower()),
        None,
    )
    if canonical_name is None:
        raise ValueError(f"Focus '{name}' does not exist")

    focuses = [focus for focus in state["focuses"] if focus.lower() != name.lower()]
    active = (
        None
        if state["active"] and state["active"].lower() == name.lower()
        else state["active"]
    )
    features = {
        focus: feature
        for focus, feature in state["features"].items()
        if focus != canonical_name
    }
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=focuses,
        active=active,
        features=features,
    )
    return {"focuses": focuses, "active": active, "features": features}


async def clear_active_focus() -> dict:
    state = await list_focus_areas()
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=state["focuses"],
        active=None,
        features=state["features"],
    )
    return {"focuses": state["focuses"], "active": None, "features": state["features"]}
