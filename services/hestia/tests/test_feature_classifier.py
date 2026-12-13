"""Tests for story feature classification."""

import asyncio
from unittest.mock import AsyncMock, patch

from feature_classifier import (
    classify_backlog,
    classify_story,
    get_feature_for,
    list_story_features,
    match_feature,
)


def _backlog():
    return [
        {
            "identifier": "COM-101",
            "title": "First story",
            "parent": "COM-100",
            "state": "Backlog",
            "priority": 2,
        },
        {
            "identifier": "COM-102",
            "title": "Second story",
            "parent": "COM-100",
            "state": "Todo",
            "priority": 3,
        },
        {
            "identifier": "COM-103",
            "title": "Done story",
            "parent": "COM-100",
            "state": "Done",
            "priority": 1,
        },
        {
            "identifier": "COM-100",
            "title": "Epic",
            "parent": None,
            "state": "Backlog",
            "priority": 1,
        },
    ]


class TestMatchFeature:
    def test_returns_longest_matching_feature(self):
        assert match_feature("Product Owner progress rollup") == "Product Owner"
        assert match_feature("blog writer improvements") == "Blog Writer"

    def test_returns_none_when_no_feature_matches(self):
        assert match_feature("unrelated work") is None

    def test_returns_none_for_empty_or_none_text(self):
        assert match_feature("") is None
        assert match_feature(None) is None


class TestClassifyStory:
    def test_returns_canonical_feature(self):
        with patch(
            "feature_classifier.generate_text",
            new=AsyncMock(return_value="Product Owner"),
        ):
            result = asyncio.run(classify_story({"identifier": "COM-1"}))

        assert result == "Product Owner"

    def test_normalizes_case_and_whitespace(self):
        with patch(
            "feature_classifier.generate_text",
            new=AsyncMock(return_value='  "product owner"  '),
        ):
            result = asyncio.run(classify_story({"identifier": "COM-1"}))

        assert result == "Product Owner"

    def test_preserves_unclassified(self):
        with patch(
            "feature_classifier.generate_text",
            new=AsyncMock(return_value="unclassified"),
        ):
            result = asyncio.run(classify_story({"identifier": "COM-1"}))

        assert result == "unclassified"

    def test_returns_unclassified_for_gibberish(self):
        with patch(
            "feature_classifier.generate_text",
            new=AsyncMock(return_value="gibberish"),
        ):
            result = asyncio.run(classify_story({"identifier": "COM-1"}))

        assert result == "unclassified"


class TestClassifyBacklog:
    def test_classifies_and_persists_only_active_leaves(self):
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(side_effect=["Product Owner", "Oracle"]),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog())

        assert result["classified"] == 2
        assert result["by_feature"] == {"Product Owner": 1, "Oracle": 1}
        assert result["skipped_done"] == 2
        assert put_item.await_count == 2
        assert [call.args[1] for call in put_item.await_args_list] == [
            "COM-101",
            "COM-102",
        ]

    def test_skips_story_when_classification_fails(self):
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(side_effect=[Exception("boom"), "Oracle"]),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog())

        assert result["classified"] == 1
        assert result["by_feature"] == {"Oracle": 1}
        assert put_item.await_count == 1
        assert put_item.await_args_list[0].args[1] == "COM-102"

    def test_dry_run_does_not_persist(self):
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(return_value="Product Owner"),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog(dry_run=True))

        assert result["classified"] == 2
        put_item.assert_not_awaited()

    def test_counts_unclassified_stories(self):
        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(return_value="unclassified"),
            ),
            patch("feature_classifier.put_item", new=AsyncMock()),
        ):
            result = asyncio.run(classify_backlog())

        assert result["classified"] == 0
        assert result["unclassified"] == 2


class TestGetFeatureFor:
    def test_returns_persisted_feature(self):
        with patch(
            "feature_classifier.get_item",
            new=AsyncMock(return_value={"feature": "Oracle"}),
        ):
            result = asyncio.run(get_feature_for("COM-1"))

        assert result == "Oracle"

    def test_returns_none_when_no_item_exists(self):
        with patch("feature_classifier.get_item", new=AsyncMock(return_value=None)):
            result = asyncio.run(get_feature_for("COM-1"))

        assert result is None


class TestListStoryFeatures:
    def test_returns_only_valid_story_feature_pairs(self):
        items = [
            {"id": "COM-1", "feature": "Oracle"},
            {"id": "COM-2", "feature": ""},
            {"id": "COM-3"},
            {"feature": "Wiki"},
        ]

        with patch("feature_classifier.query_items", new=AsyncMock(return_value=items)):
            result = asyncio.run(list_story_features())

        assert result == {"COM-1": "Oracle"}
