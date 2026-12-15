"""Helpers for tagging story titles with Oracle scope profiles."""

from scope_profiles import ALLOCATION_NAMES

PROFILE_PREFIXES: dict[str, str] = {name: f"[{name}]" for name in ALLOCATION_NAMES}


def parse_profile_tag(title: str) -> str | None:
    """Return the profile tag at the start of a title, if present."""
    normalized = title.lstrip()
    for profile, prefix in PROFILE_PREFIXES.items():
        if normalized == prefix or normalized.startswith(f"{prefix} "):
            return profile
    return None


def apply_profile_prefix(title: str, profile: str) -> str:
    """Apply one profile prefix to a title without double-prefixing."""
    if parse_profile_tag(title) is not None or profile not in PROFILE_PREFIXES:
        return title
    return f"{PROFILE_PREFIXES[profile]} {title.strip()}"
