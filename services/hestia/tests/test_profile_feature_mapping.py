"""COM-10538: profile <-> feature map routing in classification and PO."""

import asyncio
from unittest.mock import AsyncMock, patch

import feature_classifier as fc
import po


def test_map_lookup_per_feature_is_canonical_and_complete():
    from shared.profiles import PROFILE_FEATURES, validate_profile_features

    assert validate_profile_features(fc.CANONICAL_FEATURES) is True
    mapped = {feature for features in PROFILE_FEATURES.values() for feature in features}
    assert mapped == set(fc.CANONICAL_FEATURES)
    assert fc.feature_profile("SEO") == "completeautomate"
    assert fc.feature_profile("Marketing") == "completeautomate"
    assert fc.feature_profile("Content Strategy") == "completeautomate"
    assert fc.feature_profile("Blog Writer") == "vimalmenon"
    assert fc.feature_profile("YouTube Script") == "vimalmenon"
    for feature in (
        "Product Owner",
        "Oracle",
        "Code Analyst",
        "UX Designer",
        "Quality Assurance",
        "Wiki",
        "Observability",
    ):
        assert fc.feature_profile(feature) == "admin"


def test_label_beats_feature_map_and_unmapped_yields_no_suggestion():
    untagged = fc.profile_suggestion({"title": "SEO audit", "labels": []})
    assert untagged == {
        "profile": "completeautomate",
        "explicit": False,
        "suggested_profile": "completeautomate",
        "source": "feature",
        "feature": "SEO",
    }
    labelled = fc.profile_suggestion(
        {"title": "SEO audit", "labels": ["profile:vimalmenon", "agent:mac2"]}
    )
    assert labelled["profile"] == "vimalmenon"
    assert labelled["explicit"] is True
    assert labelled["suggested_profile"] is None
    assert labelled["source"] == "label"
    tagged_title = fc.profile_suggestion(
        {"title": "[admin] Marketing page", "labels": []}
    )
    assert tagged_title["profile"] == "admin"
    assert tagged_title["explicit"] is True
    unmapped = fc.profile_suggestion({"title": "random work", "labels": []})
    assert unmapped["profile"] is None
    assert unmapped["suggested_profile"] is None
    assert unmapped["source"] is None
    unknown = fc.profile_suggestion(
        {"title": "random", "labels": []}, feature="Not A Feature"
    )
    assert unknown["profile"] is None
    assert fc.suggested_profile_for_story({"title": "Oracle dashboard"}) == "admin"


def test_classification_persists_and_reports_suggested_profile():
    put_item = AsyncMock()
    with patch("feature_classifier.put_item", new=put_item):
        assert asyncio.run(fc.classify_story_on_create("COM-9", "SEO audit")) == "SEO"
    kwargs = put_item.await_args.kwargs
    assert kwargs["feature"] == "SEO"
    assert kwargs["suggested_profile"] == "completeautomate"
    assert kwargs["profile_source"] == "feature"

    put_item.reset_mock()
    with patch("feature_classifier.put_item", new=put_item):
        asyncio.run(
            fc.classify_story_on_create(
                "COM-10", "SEO audit", labels=["profile:vimalmenon"]
            )
        )
    assert put_item.await_args.kwargs["suggested_profile"] == "vimalmenon"
    assert put_item.await_args.kwargs["profile_source"] == "label"


def test_classify_backlog_reports_profile_suggestions():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Marketing page",
            "description": "",
            "state": "Backlog",
            "parent": None,
            "labels": [],
        },
        {
            "identifier": "COM-2",
            "title": "Oracle dashboard",
            "description": "",
            "state": "Backlog",
            "parent": None,
            "labels": ["profile:vimalmenon"],
        },
        {
            "identifier": "COM-3",
            "title": "Unmapped thing",
            "description": "",
            "state": "Backlog",
            "parent": None,
            "labels": [],
        },
    ]
    with (
        patch("feature_classifier.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("feature_classifier.list_story_features", new=AsyncMock(return_value={})),
        patch(
            "feature_classifier.classify_story",
            new=AsyncMock(side_effect=["Marketing", "Oracle", "unclassified"]),
        ),
        patch("feature_classifier.put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(fc.classify_backlog())
    assert result["profile_suggestions"] == {"COM-1": "completeautomate"}
    assert put.await_count == 3


def test_po_proposes_profile_from_map_without_overwriting_explicit():
    proposal = po.propose_story_profile({"title": "Marketing landing page"})
    assert proposal["profile"] == "completeautomate"
    assert proposal["suggested_profile"] == "completeautomate"
    explicit = po.propose_story_profile(
        {"title": "Marketing landing page", "labels": ["profile:admin"]}
    )
    assert explicit["profile"] == "admin"
    assert explicit["suggested_profile"] is None

    created = {"identifier": "COM-50"}
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po.review_and_refine_story", new=AsyncMock(return_value={})),
        patch("po.create_issue", new=AsyncMock(return_value=created)) as create,
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
        patch(
            "scope_profiles.get_active_profile",
            new=AsyncMock(return_value="completeautomate"),
        ),
    ):
        asyncio.run(po.create_story("SEO landing page", "description"))
        assert create.await_args.args[4] == ["profile:completeautomate"]
        create.reset_mock()
        asyncio.run(
            po.create_story("SEO landing page", "description", profile="vimalmenon")
        )
        assert create.await_args.args[4] == ["profile:vimalmenon"]
