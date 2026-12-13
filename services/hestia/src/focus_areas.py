from clio_client import get_item, put_item

FOCUS_AREAS_APP = "oracle-focus"
FOCUS_AREAS_ID = "areas"


async def list_focus_areas() -> dict:
    item = await get_item(FOCUS_AREAS_APP, FOCUS_AREAS_ID)
    if not item:
        return {"focuses": [], "active": None}

    focuses = item.get("focuses", [])
    active = item.get("active")
    return {
        "focuses": (
            [focus for focus in focuses if isinstance(focus, str)]
            if isinstance(focuses, list)
            else []
        ),
        "active": active if isinstance(active, str) else None,
    }


async def add_focus_area(name: str) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Focus name is required")
    if len(name) > 80:
        raise ValueError("Focus name is too long")

    state = await list_focus_areas()
    if any(focus.lower() == name.lower() for focus in state["focuses"]):
        raise ValueError(f"Focus '{name}' already exists")

    focuses = [*state["focuses"], name]
    active = state["active"] or name
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=focuses,
        active=active,
    )
    return {"focuses": focuses, "active": active}


async def activate_focus_area(name: str) -> dict:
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

    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=state["focuses"],
        active=canonical_name,
    )
    return {"focuses": state["focuses"], "active": canonical_name}


async def get_active_focus_area() -> str | None:
    """Return the active focus area name, or None if none is set."""
    return (await list_focus_areas())["active"]


async def set_active_focus_area(name: str) -> dict:
    """Activate a focus area, adding it to the list if not already present (case-insensitive)."""
    name = name.strip()
    if not name:
        raise ValueError("Focus name is required")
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
    await put_item(FOCUS_AREAS_APP, FOCUS_AREAS_ID, focuses=focuses, active=canonical)
    return {"focuses": focuses, "active": canonical}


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
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=focuses,
        active=active,
    )
    return {"focuses": focuses, "active": active}


async def clear_active_focus() -> dict:
    state = await list_focus_areas()
    await put_item(
        FOCUS_AREAS_APP,
        FOCUS_AREAS_ID,
        focuses=state["focuses"],
        active=None,
    )
    return {"focuses": state["focuses"], "active": None}
