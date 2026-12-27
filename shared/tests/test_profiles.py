import pytest
from shared.profiles import (
    DEFAULT_STORY_PROFILE,
    PROFILE_LABEL_PREFIX,
    STORY_PROFILES,
    ProfileLabelError,
    profile_label,
    profile_labels,
    validate_profile,
    validate_profile_if_present,
)


def test_default_profile_is_on_the_allowlist():
    assert DEFAULT_STORY_PROFILE in STORY_PROFILES


@pytest.mark.parametrize("name", STORY_PROFILES)
def test_every_allowlisted_profile_round_trips(name):
    assert validate_profile([profile_label(name), "agent:mac4"]) == name


def test_missing_profile_label_is_rejected():
    with pytest.raises(ProfileLabelError) as excinfo:
        validate_profile(["agent:mac4", "Backend"])
    assert "exactly one profile label" in str(excinfo.value)
    for name in STORY_PROFILES:
        assert f"{PROFILE_LABEL_PREFIX}{name}" in str(excinfo.value)


def test_none_labels_are_rejected():
    with pytest.raises(ProfileLabelError):
        validate_profile(None)


def test_two_profile_labels_are_rejected():
    with pytest.raises(ProfileLabelError) as excinfo:
        validate_profile([profile_label("admin"), profile_label("vimalmenon")])
    assert "multiple profile labels" in str(excinfo.value)


def test_profile_outside_the_allowlist_is_rejected():
    with pytest.raises(ProfileLabelError) as excinfo:
        validate_profile(["profile:mobile"])
    assert "unknown profile 'mobile'" in str(excinfo.value)


def test_profile_label_rejects_a_name_outside_the_allowlist():
    with pytest.raises(ProfileLabelError):
        profile_label("mobile")


def test_profile_labels_only_returns_profile_prefixed_labels():
    labels = ["agent:mac4", "profile:admin", "Backend", "profile:vimalmenon"]
    assert profile_labels(labels) == ["profile:admin", "profile:vimalmenon"]


def test_validate_profile_if_present_allows_no_profile_label():
    assert validate_profile_if_present(["agent:mac4"]) is None
    assert validate_profile_if_present(None) is None


def test_validate_profile_if_present_still_rejects_bad_profile_labels():
    with pytest.raises(ProfileLabelError):
        validate_profile_if_present([profile_label("admin"), profile_label("vimalmenon")])
    with pytest.raises(ProfileLabelError):
        validate_profile_if_present(["profile:mobile"])
    assert validate_profile_if_present([profile_label("admin")]) == "admin"


def test_profile_features_lookup_and_validation():
    from shared.profiles import (
        PROFILE_FEATURES,
        ProfileFeatureMapError,
        feature_profile,
        features_for_profile,
        validate_profile_features,
    )

    assert feature_profile("Marketing") == "completeautomate"
    assert feature_profile("seo") == "completeautomate"
    assert feature_profile("Content Strategy") == "completeautomate"
    assert feature_profile("Blog Writer") == "vimalmenon"
    assert feature_profile("YouTube Script") == "vimalmenon"
    assert feature_profile("Product Owner") == "admin"
    assert feature_profile("Oracle") == "admin"
    assert feature_profile("Code Analyst") == "admin"
    assert feature_profile("UX Designer") == "admin"
    assert feature_profile("Quality Assurance") == "admin"
    assert feature_profile("Wiki") == "admin"
    assert feature_profile("Observability") == "admin"
    assert feature_profile("Unknown Feature") is None
    assert features_for_profile("completeautomate") == PROFILE_FEATURES["completeautomate"]
    canonical = [f for features in PROFILE_FEATURES.values() for f in features]
    assert validate_profile_features(canonical) is True

    import shared.profiles as profiles

    original = profiles.PROFILE_FEATURES
    try:
        profiles.PROFILE_FEATURES = {**original, "completeautomate": ("Markteing",)}
        with pytest.raises(ProfileFeatureMapError, match="unknown feature 'Markteing'"):
            validate_profile_features(canonical)
        profiles.PROFILE_FEATURES = {**original, "completeautomate": ("Marketing", "Marketing")}
        with pytest.raises(ProfileFeatureMapError, match="mapped to multiple profiles"):
            validate_profile_features(canonical)
        profiles.PROFILE_FEATURES = {
            "completeautomate": original["completeautomate"],
            "vimalmenon": original["vimalmenon"],
            "admin": original["admin"][:-1],
        }
        with pytest.raises(ProfileFeatureMapError, match="missing from PROFILE_FEATURES"):
            validate_profile_features(canonical)
    finally:
        profiles.PROFILE_FEATURES = original
