"""Story profile labels — the single source of truth for ``profile:<name>``.

A story carries exactly one profile label naming the product surface it works on
(admin dashboard, the completeautomate marketing site, vimalmenon.com).  The
allowlist below is the only place new profiles are added; every validation path
(Mnemosyne create, Hestia create_story, the backfill script, the admin UI)
imports from here.
"""

STORY_PROFILES: tuple[str, ...] = ("admin", "completeautomate", "vimalmenon")
PROFILE_LABEL_PREFIX = "profile:"
DEFAULT_STORY_PROFILE = "admin"


class ProfileLabelError(ValueError):
    """A story's profile labels are missing, duplicated or not on the allowlist."""


def profile_label(profile: str) -> str:
    """Return the label for ``profile``, rejecting names outside the allowlist."""
    if profile not in STORY_PROFILES:
        raise ProfileLabelError(
            f"unknown profile '{profile}' (allowed: {', '.join(STORY_PROFILES)})"
        )
    return f"{PROFILE_LABEL_PREFIX}{profile}"


def profile_labels(labels: list[str] | tuple[str, ...] | None) -> list[str]:
    """Every ``profile:*`` label on a story, in the order given."""
    return [label for label in labels or () if label.startswith(PROFILE_LABEL_PREFIX)]


def validate_profile(labels: list[str] | tuple[str, ...] | None) -> str:
    """Return the one valid profile on ``labels`` or raise :class:`ProfileLabelError`."""
    found = profile_labels(labels)
    if not found:
        allowed = ", ".join(f"{PROFILE_LABEL_PREFIX}{name}" for name in STORY_PROFILES)
        raise ProfileLabelError(f"story needs exactly one profile label ({allowed})")
    if len(found) > 1:
        raise ProfileLabelError(
            f"story has multiple profile labels: {', '.join(sorted(found))}"
        )
    name = found[0][len(PROFILE_LABEL_PREFIX) :]
    if name not in STORY_PROFILES:
        raise ProfileLabelError(
            f"unknown profile '{name}' (allowed: {', '.join(STORY_PROFILES)})"
        )
    return name


def validate_profile_if_present(labels: list[str] | tuple[str, ...] | None) -> str | None:
    """Validate the story's profile label when it has one, else return None.

    Mnemosyne stores issues that are not stories (retros, analyses, imports) and
    grandfathered rows carry no profile label, so zero labels pass here; the
    story-creation API in Hestia is what makes the label mandatory.
    """
    return validate_profile(labels) if profile_labels(labels) else None
