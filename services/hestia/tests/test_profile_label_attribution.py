import pytest
from story_attribution import (
    attribute_story_profile,
    profile_from_labels,
    website_profile_from_labels,
)


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["profile:admin"], "admin"),
        (["profile:vimalmenon"], "vimalmenon"),
        (["profile:completeautomate"], "completeautomate"),
        (["profile:admin", "vimalmenon.com"], "admin"),
        (["bug", "profile:admin"], "admin"),
        ([], None),
        (None, None),
        (["profile:unknown"], None),
        (["profile:admin", "profile:vimalmenon"], None),
        (["[admin]"], None),
    ],
)
def test_profile_from_labels(labels, expected):
    assert profile_from_labels(labels) == expected


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["admin.completeautomate.com"], "admin"),
        (["vimalmenon.com"], "vimalmenon"),
        (["VIMALMENON.COM"], "vimalmenon"),
        (["completeautomate.com", "vimalmenon.com"], None),
        (["profile:admin"], None),
        ([], None),
        ("not-a-list", None),
    ],
)
def test_website_profile_from_labels(labels, expected):
    assert website_profile_from_labels(labels) == expected


def test_attribute_story_profile_prefers_label_and_retires_title_prefix():
    assert (
        attribute_story_profile({"title": "no prefix", "labels": ["profile:admin"]})
        == "admin"
    )
    assert (
        attribute_story_profile(
            {
                "title": "[vimalmenon] conflicting prefix",
                "labels": ["profile:admin"],
            }
        )
        == "admin"
    )
    assert (
        attribute_story_profile({"title": "[admin] prefix only", "labels": []}) is None
    )
    assert attribute_story_profile({"title": "[admin] no labels"}) is None
    assert attribute_story_profile({"labels": ["profile:admin"]}) == "admin"
    assert attribute_story_profile({"labels": ["vimalmenon.com"]}) == "vimalmenon"
    assert (
        attribute_story_profile(
            {"labels": ["vimalmenon.com"]}, allow_website_fallback=False
        )
        is None
    )
    assert attribute_story_profile({"labels": ["other-label"]}) is None
