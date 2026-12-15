from title_prefix import apply_profile_prefix, parse_profile_tag
from ux_story_generator import ensure_ux_prefix


def test_apply_profile_prefix_adds_prefix():
    assert apply_profile_prefix("Make it nicer", "admin") == "[admin] Make it nicer"


def test_apply_profile_prefix_is_idempotent():
    title = "[admin] Make it nicer"
    assert (
        apply_profile_prefix(apply_profile_prefix("Make it nicer", "admin"), "admin")
        == title
    )
    assert apply_profile_prefix(title, "admin") == title


def test_apply_different_profile_to_prefixed_title_is_unchanged():
    title = "[admin] Make it nicer"
    assert apply_profile_prefix(title, "vimalmenon") == title


def test_apply_profile_prefix_unknown_profile_is_unchanged():
    title = "Make it nicer"
    assert apply_profile_prefix(title, "unknown") == title


def test_parse_profile_tag():
    assert parse_profile_tag("[vimalmenon] Title") == "vimalmenon"
    assert parse_profile_tag("Title") is None
    assert parse_profile_tag("") is None
    assert parse_profile_tag("[admin]foo") is None


def test_profile_prefix_composes_outside_ux_prefix():
    result = apply_profile_prefix(ensure_ux_prefix("Make it nicer"), "admin")
    assert result == "[admin] UX: Make it nicer"
    assert parse_profile_tag(result) == "admin"
