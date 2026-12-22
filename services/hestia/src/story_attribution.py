"""Canonical story profile attribution from ``profile:<name>`` labels.

The ``[name]`` title prefix is retired for allocation/quota attribution: only
the ``profile:<name>`` label identifies a story's profile.  Website labels are
a secondary fallback used only when a story carries no profile label.
"""

from shared.profiles import (
    PROFILE_LABEL_PREFIX,
    STORY_PROFILES,
    profile_labels,
)

WEBSITE_LABELS: dict[str, str] = {
    "admin": "admin.completeautomate.com",
    "completeautomate": "completeautomate.com",
    "vimalmenon": "vimalmenon.com",
}


def profile_from_labels(labels: object) -> str | None:
    """Return the single allowlisted ``profile:<name>`` label, else ``None``."""
    if not isinstance(labels, (list, tuple)):
        return None
    found = profile_labels([label for label in labels if isinstance(label, str)])
    if len(found) != 1:
        return None
    name = found[0][len(PROFILE_LABEL_PREFIX) :]
    return name if name in STORY_PROFILES else None


def website_profile_from_labels(labels: object) -> str | None:
    """Return the profile matching a website label, when unambiguous."""
    if not isinstance(labels, (list, tuple)):
        return None
    matched = {
        profile
        for profile, website in WEBSITE_LABELS.items()
        if any(
            isinstance(label, str) and label.casefold() == website for label in labels
        )
    }
    return next(iter(matched)) if len(matched) == 1 else None


def attribute_story_profile(
    story: dict, *, allow_website_fallback: bool = True
) -> str | None:
    """Attribute a story by profile label, with optional website fallback.

    The title prefix is intentionally not read.  When no ``profile:<name>``
    label exists and ``allow_website_fallback`` is true, a single matching
    website label is used as the documented secondary signal.
    """
    labels = story.get("labels")
    profile = profile_from_labels(labels)
    if profile is not None:
        return profile
    if not allow_website_fallback:
        return None
    return website_profile_from_labels(labels)
