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
