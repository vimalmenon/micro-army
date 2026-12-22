"""Viewport matrix definitions and per-profile expansion for Argus captures."""

import json
import os

DEFAULT_VIEWPORTS: tuple[dict, ...] = (
    {"name": "mobile", "width": 375, "height": 812},
    {"name": "tablet", "width": 768, "height": 1024},
    {"name": "desktop", "width": 1440, "height": 900},
)

PROFILE_ALIASES = {
    "completeautomate": "completeautomate",
    "complete-automate": "completeautomate",
    "complete_automate": "completeautomate",
    "vimalmenon": "vimalmenon",
    "vimal-menon": "vimalmenon",
    "vimal_menon": "vimalmenon",
    "admin": "admin",
    "default": "admin",
}
PROFILE_WEBSITES = {
    "completeautomate": "complete-automate",
    "vimalmenon": "vimal-menon",
    "admin": "admin",
}


def normalize_profile(profile: object) -> str:
    text = str(profile or "").strip().lower()
    if not text:
        return ""
    return PROFILE_ALIASES.get(text, text)


def website_for_profile(profile: object) -> str:
    canonical = normalize_profile(profile)
    return PROFILE_WEBSITES.get(canonical, canonical)


def _clean_viewport_entry(entry: object, defaults: dict[str, dict]) -> dict:
    if isinstance(entry, str):
        name = entry.strip().lower()
        if name in defaults:
            return dict(defaults[name])
        raise ValueError(f"unknown viewport '{entry}'")
    if not isinstance(entry, dict):
        raise ValueError("viewport entries must be objects or default names")
    name = str(entry.get("name") or "").strip().lower()
    if not name:
        raise ValueError("viewport name is required")
    fallback = defaults.get(name, {})
    try:
        width = int(entry.get("width", fallback.get("width")))
        height = int(entry.get("height", fallback.get("height")))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"viewport '{name}' width/height must be integers") from exc
    if width <= 0 or height <= 0:
        raise ValueError(f"viewport '{name}' width/height must be positive")
    return {"name": name, "width": width, "height": height}


def parse_profile_viewports(raw: object = None) -> dict[str, list[dict]]:
    """Parse optional per-profile viewport definitions (JSON or mapping)."""
    if raw is None:
        raw = os.getenv("ARGUS_PROFILE_VIEWPORTS", "").strip()
        if not raw:
            return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ValueError("ARGUS_PROFILE_VIEWPORTS must be valid JSON") from exc
    if not isinstance(raw, dict):
        raise ValueError("profile viewport configuration must be an object")
    defaults = {item["name"]: item for item in DEFAULT_VIEWPORTS}
    parsed: dict[str, list[dict]] = {}
    for profile, entries in raw.items():
        name = normalize_profile(profile)
        if not name:
            continue
        if not isinstance(entries, list):
            raise ValueError(f"viewports for profile '{profile}' must be a list")
        cleaned = []
        seen = set()
        for entry in entries:
            viewport = _clean_viewport_entry(entry, defaults)
            if viewport["name"] in seen:
                raise ValueError(
                    f"duplicate viewport '{viewport['name']}' for profile '{profile}'"
                )
            seen.add(viewport["name"])
            cleaned.append(viewport)
        parsed[name] = cleaned
    return parsed


def expand_viewport_matrix(
    profile: object = None, *, overrides: object = None
) -> list[dict]:
    """Return the default mobile/tablet/desktop matrix extended per profile.

    A profile may add viewports or override a default viewport's dimensions.
    Defaults always come first in stable order; custom viewports follow.
    """
    canonical = normalize_profile(profile)
    matrix = [dict(item) for item in DEFAULT_VIEWPORTS]
    configured = (
        parse_profile_viewports(overrides)
        if overrides is not None
        else parse_profile_viewports()
    )
    extras = configured.get(canonical, [])
    if not extras and canonical:
        extras = configured.get("", [])
    by_name = {item["name"]: index for index, item in enumerate(matrix)}
    for entry in extras:
        if entry["name"] in by_name:
            matrix[by_name[entry["name"]]] = dict(entry)
        else:
            by_name[entry["name"]] = len(matrix)
            matrix.append(dict(entry))
    return matrix


def viewport_sizes(
    profile: object = None, *, overrides: object = None
) -> dict[str, dict]:
    return {
        item["name"]: item
        for item in expand_viewport_matrix(profile, overrides=overrides)
    }
