"""Tests for story feature classification."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from feature_classifier import (
    CANONICAL_FEATURES,
    FEATURE_KEYS,
    FEATURES_APP,
    classify_backlog,
    classify_story,
    classify_story_on_create,
    feature_stories,
    get_feature_for,
    list_story_features,
    match_feature,
    rollup_story_features,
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

    def test_returns_canonical_for_alias(self):
        assert match_feature("PO") == "Product Owner"
        assert match_feature("UX") == "UX Designer"

    def test_alias_requires_word_boundary(self):
        assert match_feature("portfolio") is None
        assert match_feature("luxury") is None

    def test_alias_matches_within_text(self):
        assert match_feature("focus the po area") == "Product Owner"

    @pytest.mark.parametrize(
        ("text", "feature"),
        [
            ("seo audit of the site", "SEO"),
            ("content strategist review", "Content Strategy"),
            ("SEO", "SEO"),
            ("Content Strategy", "Content Strategy"),
            ("Content Strategy roadmap", "Content Strategy"),
        ],
    )
    def test_matches_seo_and_content_strategy(self, text, feature):
        assert match_feature(text) == feature


def test_seo_and_content_strategy_are_canonical():
    assert FEATURE_KEYS["seo"]["name"] == "SEO"
    assert FEATURE_KEYS["content-strategy"]["name"] == "Content Strategy"
    assert {"SEO", "Content Strategy"}.issubset(CANONICAL_FEATURES)


class TestClassifyStoryOnCreate:
    def test_deterministic_match_persists(self):
        put_item = AsyncMock()

        with patch("feature_classifier.put_item", new=put_item):
            result = asyncio.run(
                classify_story_on_create("COM-9", "Product Owner dashboard")
            )

        assert result == "Product Owner"
        put_item.assert_awaited_once()
        assert put_item.await_args is not None
        assert put_item.await_args.args[0] == FEATURES_APP
        assert put_item.await_args.args[1] == "COM-9"
        assert put_item.await_args.kwargs["feature"] == "Product Owner"

    def test_llm_fallback_when_no_substring(self):
        classify = AsyncMock(return_value="Oracle")
        put_item = AsyncMock()

        with (
            patch("feature_classifier.classify_story", new=classify),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_story_on_create("COM-9", "ship the thing"))

        assert result == "Oracle"
        classify.assert_awaited_once()
        put_item.assert_awaited_once()

    def test_fails_soft_returns_none(self):
        classify = AsyncMock(side_effect=Exception("boom"))
        put_item = AsyncMock()

        with (
            patch("feature_classifier.classify_story", new=classify),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_story_on_create("COM-9", "ship the thing"))

        assert result is None
        put_item.assert_not_awaited()

    def test_unclassified_does_not_persist(self):
        classify = AsyncMock(return_value="unclassified")
        put_item = AsyncMock()

        with (
            patch("feature_classifier.classify_story", new=classify),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_story_on_create("COM-9", "ship the thing"))

        assert result is None
        put_item.assert_not_awaited()


class TestClassifyStory:
    def test_lessons_lookup_fast_local_pg_has_no_timeout_error(self, monkeypatch, caplog):
        """COM-30: feature-classifier uses fast local-PG lessons without TimeoutError."""
        import agent_lessons as lessons

        async def fast_lookup(*args, **kwargs):
            await asyncio.sleep(0.01)
            return [
                {
                    "id": "lesson-fc",
                    "text": "Prefer local PostgreSQL lessons lookup",
                    "scope": "role",
                    "scope_id": "feature-classifier",
                }
            ]

        monkeypatch.setattr(lessons, "lessons_for_agent", fast_lookup)
        generate = AsyncMock(return_value="Product Owner")
        with patch("feature_classifier.generate_text", new=generate):
            result = asyncio.run(classify_story({"identifier": "COM-30"}))

        assert result == "Product Owner"
        assert "Prefer local PostgreSQL lessons lookup" in generate.await_args.kwargs["system"]
        assert "TimeoutError" not in caplog.text

    def test_lessons_lookup_timeout_fails_open_for_classifier(self, monkeypatch, caplog):
        """COM-30: even a slow lookup never raises TimeoutError out of classify_story."""
        import agent_lessons as lessons

        async def slow_lookup(*args, **kwargs):
            await asyncio.sleep(5)
            return []

        monkeypatch.setattr(lessons, "lessons_for_agent", slow_lookup)
        monkeypatch.setattr(lessons, "PROMPT_LOOKUP_TIMEOUT", 0.01)
        with patch(
            "feature_classifier.generate_text",
            new=AsyncMock(return_value="Product Owner"),
        ):
            result = asyncio.run(classify_story({"identifier": "COM-30"}))

        assert result == "Product Owner"
        assert "Could not inject lessons for feature-classifier" in caplog.text
        assert "TimeoutError" in caplog.text

    @pytest.mark.parametrize(
        ("reply", "feature"),
        [("SEO", "SEO"), ("Content Strategist", "Content Strategy")],
    )
    def test_classifies_seo_and_content_strategy(self, reply, feature):
        with patch(
            "feature_classifier.generate_text", new=AsyncMock(return_value=reply)
        ):
            assert asyncio.run(classify_story({"identifier": "COM-1"})) == feature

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
    def test_classifies_epic_and_inherits_to_children(self):
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(return_value="Product Owner"),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog())

        # The epic plus its three children all get the epic's category.
        assert result["classified"] == 4
        assert result["inherited"] == 3
        assert result["skipped_mapped"] == 0
        assert result["batch_full"] is False
        assert result["by_feature"] == {"Product Owner": 4}
        assert [call.args[1] for call in put_item.await_args_list] == [
            "COM-100",
            "COM-101",
            "COM-102",
            "COM-103",
        ]

    def test_overwrites_stale_child_mapping(self):
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={"COM-101": "Wiki"}),
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(return_value="Oracle"),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog())

        assert result["classified"] == 4
        assert result["inherited"] == 3
        # COM-101's stale "Wiki" mapping is overwritten to the epic's category.
        com101 = [c for c in put_item.await_args_list if c.args[1] == "COM-101"]
        assert len(com101) == 1
        assert com101[0].kwargs["feature"] == "Oracle"

    def test_reuses_mapped_epic_and_skips_matching_children(self):
        put_item = AsyncMock()
        classify_story = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(
                    return_value={
                        "COM-100": "Product Owner",
                        "COM-101": "Product Owner",
                        "COM-102": "Product Owner",
                    }
                ),
            ),
            patch("feature_classifier.classify_story", new=classify_story),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog())

        # Mapped epic + matching children are skipped with no LLM call; only the
        # unmapped child (COM-103) inherits the epic's category.
        assert result["classified"] == 1
        assert result["inherited"] == 1
        assert result["skipped_mapped"] == 3
        assert result["batch_full"] is False
        classify_story.assert_not_awaited()
        assert [call.args[1] for call in put_item.await_args_list] == ["COM-103"]

    def test_classifies_standalone_leaf_and_child(self):
        backlog = [
            {
                "identifier": "COM-200",
                "title": "Epic",
                "parent": None,
                "state": "Backlog",
                "priority": 1,
            },
            {
                "identifier": "COM-201",
                "title": "Child story",
                "parent": "COM-200",
                "state": "Todo",
                "priority": 2,
            },
            {
                "identifier": "COM-202",
                "title": "Standalone story",
                "parent": None,
                "state": "Todo",
                "priority": 3,
            },
        ]
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog",
                new=AsyncMock(return_value=backlog),
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(side_effect=["Oracle", "Wiki"]),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog())

        # Epic + its child inherit "Oracle"; the standalone leaf is "Wiki".
        assert result["classified"] == 3
        assert result["inherited"] == 1
        assert result["by_feature"] == {"Oracle": 2, "Wiki": 1}
        assert {call.args[1] for call in put_item.await_args_list} == {
            "COM-200",
            "COM-201",
            "COM-202",
        }

    def test_batch_cap_stops_after_budget_exhausted(self):
        backlog = [
            {"identifier": "COM-101", "parent": "COM-100", "state": "Todo"},
            {"identifier": "COM-100", "parent": None, "state": "Backlog"},
            {"identifier": "COM-201", "parent": "COM-200", "state": "Todo"},
            {"identifier": "COM-200", "parent": None, "state": "Backlog"},
        ]
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=backlog)
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(return_value="Oracle"),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog(batch=1))

        # batch=1 allows one LLM classification: the first epic only. Its child
        # inherits (free, no LLM), the second epic is left for the next run.
        assert result["classified"] == 2
        assert result["inherited"] == 1
        assert result["batch_full"] is True
        assert [call.args[1] for call in put_item.await_args_list] == [
            "COM-100",
            "COM-101",
        ]

    def test_skips_story_when_classification_fails(self):
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(side_effect=Exception("boom")),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog())

        assert result["classified"] == 0
        assert result["inherited"] == 0
        assert result["unclassified"] == 0
        put_item.assert_not_awaited()

    def test_dry_run_does_not_persist(self):
        put_item = AsyncMock()

        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(return_value="Product Owner"),
            ),
            patch("feature_classifier.put_item", new=put_item),
        ):
            result = asyncio.run(classify_backlog(dry_run=True))

        assert result["classified"] == 4
        assert result["inherited"] == 3
        put_item.assert_not_awaited()

    def test_counts_unclassified_stories(self):
        with (
            patch(
                "feature_classifier.get_backlog", new=AsyncMock(return_value=_backlog())
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "feature_classifier.classify_story",
                new=AsyncMock(return_value="unclassified"),
            ),
            patch("feature_classifier.put_item", new=AsyncMock()),
        ):
            result = asyncio.run(classify_backlog())

        assert result["classified"] == 0
        assert result["unclassified"] == 4
        assert result["inherited"] == 3


class TestRollupStoryFeatures:
    def test_rolls_up_done_and_total_stories(self):
        backlog = [
            {
                "identifier": "COM-101",
                "parent": "COM-100",
                "state": "Todo",
            },
            {
                "identifier": "COM-102",
                "parent": "COM-100",
                "state": "Done",
            },
            {
                "identifier": "COM-103",
                "parent": "COM-100",
                "state": "Canceled",
            },
            {
                "identifier": "COM-104",
                "parent": "COM-100",
                "state": "Backlog",
            },
            {
                "identifier": "COM-100",
                "parent": None,
                "state": "Backlog",
            },
            {
                "identifier": "COM-105",
                "parent": "COM-100",
                "state": "Archived",
            },
        ]
        mapping = {
            "COM-101": "Product Owner",
            "COM-102": "Oracle",
            "COM-103": "unclassified",
            "COM-105": "Wiki",
        }

        with (
            patch(
                "feature_classifier.get_backlog",
                new=AsyncMock(return_value=backlog),
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value=mapping),
            ),
        ):
            result = asyncio.run(rollup_story_features())

        assert [item["feature"] for item in result["features"]] == CANONICAL_FEATURES
        assert result["features"][0] == {
            "feature": "Product Owner",
            "done": 0,
            "total": 1,
        }
        assert result["features"][1] == {
            "feature": "Oracle",
            "done": 1,
            "total": 1,
        }
        assert result["unclassified"] == {
            "feature": "unclassified",
            "done": 1,
            "total": 2,
        }
        assert result["total_stories"] == 4
        assert result["done_stories"] == 2
        assert result["classified"] == 4
        assert result["unclassified_count"] == 2

        for item in result["features"] + [result["unclassified"]]:
            assert item["done"] <= item["total"]

    def test_includes_rollup_freshness_fields(self):
        with (
            patch(
                "feature_classifier.get_backlog",
                new=AsyncMock(return_value=_backlog()),
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
        ):
            result = asyncio.run(rollup_story_features())

        assert isinstance(result["computed_at"], str)
        assert result["computed_at"].endswith("+00:00")
        assert isinstance(result["stale_after_minutes"], int)
        assert result["stale_after_minutes"] == 15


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


class TestFeatureStories:
    def test_canonical_feature_returns_only_its_stories_with_state(self):
        backlog = [
            {
                "identifier": "COM-201",
                "title": "Oracle todo",
                "parent": "COM-200",
                "state": "Todo",
            },
            {
                "identifier": "COM-202",
                "title": "Wiki done",
                "parent": "COM-200",
                "state": "Done",
            },
            {
                "identifier": "COM-203",
                "title": "Oracle done",
                "parent": "COM-200",
                "state": "Done",
            },
        ]
        mapping = {
            "COM-201": "Oracle",
            "COM-202": "Wiki",
            "COM-203": "Oracle",
        }

        with (
            patch("feature_classifier.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value=mapping),
            ),
        ):
            result = asyncio.run(feature_stories("Oracle"))

        assert result == [
            {
                "identifier": "COM-203",
                "title": "Oracle done",
                "state": "Done",
                "parent": "COM-200",
            },
            {
                "identifier": "COM-201",
                "title": "Oracle todo",
                "state": "Todo",
                "parent": "COM-200",
            },
        ]
        assert all(
            set(story) == {"identifier", "title", "state", "parent"} for story in result
        )

    def test_unclassified_returns_unmapped_and_non_canonical(self):
        backlog = [
            {
                "identifier": "COM-211",
                "title": "No mapping",
                "parent": "COM-210",
                "state": "Todo",
            },
            {
                "identifier": "COM-212",
                "title": "Explicitly unclassified",
                "parent": "COM-210",
                "state": "Backlog",
            },
            {
                "identifier": "COM-213",
                "title": "Oracle story",
                "parent": "COM-210",
                "state": "Done",
            },
        ]
        mapping = {
            "COM-212": "unclassified",
            "COM-213": "Oracle",
        }

        with (
            patch("feature_classifier.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value=mapping),
            ),
        ):
            result = asyncio.run(feature_stories("unclassified"))

        assert [story["identifier"] for story in result] == ["COM-212", "COM-211"]

    def test_unknown_feature_returns_empty_list(self):
        with (
            patch(
                "feature_classifier.get_backlog",
                new=AsyncMock(return_value=_backlog()),
            ),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value={}),
            ),
        ):
            result = asyncio.run(feature_stories("Nonexistent"))

        assert result == []

    def test_done_count_matches_rollup_invariant(self):
        backlog = [
            {
                "identifier": "COM-221",
                "title": "Oracle todo",
                "parent": "COM-220",
                "state": "Todo",
            },
            {
                "identifier": "COM-222",
                "title": "Oracle done",
                "parent": "COM-220",
                "state": "Done",
            },
            {
                "identifier": "COM-223",
                "title": "Oracle canceled",
                "parent": "COM-220",
                "state": "Canceled",
            },
            {
                "identifier": "COM-224",
                "title": "Wiki duplicate",
                "parent": "COM-220",
                "state": "Duplicate",
            },
        ]
        mapping = {
            "COM-221": "Oracle",
            "COM-222": "Oracle",
            "COM-223": "Oracle",
            "COM-224": "Wiki",
        }

        with (
            patch("feature_classifier.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value=mapping),
            ),
        ):
            stories = asyncio.run(feature_stories("Oracle"))
            rollup = asyncio.run(rollup_story_features())

        oracle_rollup = next(
            item for item in rollup["features"] if item["feature"] == "Oracle"
        )
        assert len(stories) == oracle_rollup["total"]
        assert sum(
            story["state"] in {"Done", "Canceled", "Duplicate"} for story in stories
        ) == oracle_rollup["done"]

    def test_excludes_archived_and_epics(self):
        backlog = [
            {
                "identifier": "COM-231",
                "title": "Archived Oracle story",
                "parent": "COM-230",
                "state": "Archived",
            },
            {
                "identifier": "COM-230",
                "title": "Oracle epic",
                "parent": None,
                "state": "Backlog",
            },
            {
                "identifier": "COM-232",
                "title": "Active Oracle story",
                "parent": "COM-230",
                "state": "Todo",
            },
        ]
        mapping = {
            "COM-231": "Oracle",
            "COM-230": "Oracle",
            "COM-232": "Oracle",
        }

        with (
            patch("feature_classifier.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "feature_classifier.list_story_features",
                new=AsyncMock(return_value=mapping),
            ),
        ):
            result = asyncio.run(feature_stories("Oracle"))

        assert [story["identifier"] for story in result] == ["COM-232"]
