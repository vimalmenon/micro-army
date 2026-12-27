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


# Single source of truth linking canonical story features to the product profile
# whose repo/content they belong to. Every canonical feature is mapped exactly
# once; validate_profile_features() fails loudly on typos, duplicates or gaps.
PROFILE_FEATURES: dict[str, tuple[str, ...]] = {
    "completeautomate": ("Marketing", "SEO", "Content Strategy"),
    "vimalmenon": ("Blog Writer", "YouTube Script"),
    "admin": (
        "Product Owner",
        "Oracle",
        "Code Analyst",
        "UX Designer",
        "Quality Assurance",
        "Wiki",
        "Observability",
        "Governance",
        "Security",
    ),
}


class ProfileFeatureMapError(ValueError):
    """PROFILE_FEATURES has an unknown, duplicate, or missing canonical feature."""


def validate_profile_features(canonical_features: tuple[str, ...] | list[str]) -> bool:
    """Validate PROFILE_FEATURES against the canonical feature list.

    Raises ProfileFeatureMapError when a profile is unknown, a mapped feature
    is not canonical (typo), a feature is mapped to multiple profiles, or a
    canonical feature is not mapped at all.
    """
    canonical = {str(feature) for feature in canonical_features}
    if not canonical:
        raise ProfileFeatureMapError("canonical feature list is empty")
    seen: dict[str, str] = {}
    for profile, features in PROFILE_FEATURES.items():
        if profile not in STORY_PROFILES:
            raise ProfileFeatureMapError(f"unknown profile in PROFILE_FEATURES: {profile}")
        if not features:
            raise ProfileFeatureMapError(f"profile '{profile}' maps to no features")
        for feature in features:
            if feature not in canonical:
                raise ProfileFeatureMapError(
                    f"unknown feature '{feature}' mapped to profile '{profile}'"
                )
            if feature in seen:
                raise ProfileFeatureMapError(
                    f"feature '{feature}' mapped to multiple profiles: {seen[feature]}, {profile}"
                )
            seen[feature] = profile
    missing = sorted(canonical - set(seen))
    if missing:
        raise ProfileFeatureMapError(
            "canonical features missing from PROFILE_FEATURES: " + ", ".join(missing)
        )
    return True


def feature_profile(feature: str | None) -> str | None:
    """Return the profile mapped to ``feature`` (case-insensitive), or None."""
    if not isinstance(feature, str):
        return None
    wanted = feature.strip().casefold()
    if not wanted:
        return None
    for profile, features in PROFILE_FEATURES.items():
        if any(name.casefold() == wanted for name in features):
            return profile
    return None


profile_for_feature = feature_profile


def features_for_profile(profile: str) -> tuple[str, ...]:
    if profile not in PROFILE_FEATURES:
        raise ProfileLabelError(
            f"unknown profile '{profile}' (allowed: {', '.join(STORY_PROFILES)})"
        )
    return PROFILE_FEATURES[profile]


FEATURE_PROFILE: dict[str, str] = {
    feature: profile
    for profile, features in PROFILE_FEATURES.items()
    for feature in features
}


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
