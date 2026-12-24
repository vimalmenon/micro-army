"""Tests for the AI Product Owner suggestion logic (po.py)."""

import asyncio
import logging
import random
from unittest.mock import AsyncMock, patch

import po
import pytest
from athena_client import UpstreamError
from po import (
    ANALYSIS_TOP_N,
    _active_stories,
    _analysis_is_truncated,
    _format_review_block,
    _is_duplicate_title,
    _is_ux_story,
    _normalize_title_tokens,
    _order_focus_first,
    _order_ux_first,
    _parse_improvements,
    create_story,
    create_story_from_input,
    decide,
    decide_next,
    delete_story,
    detect_drift,
    digest,
    find_duplicate_stories,
    pick_story,
    record_decision,
    review_and_refine_story,
    suggest_improvements,
    suggest_next,
)

from shared.profiles import ProfileLabelError


@pytest.fixture(autouse=True)
def _mock_on_create_classification():
    """Prevent the synchronous on-create classification from hitting the LLM in tests."""
    with patch("po.classify_story_on_create", new=AsyncMock()):
        yield


@pytest.mark.parametrize(
    ("fields", "feature_map", "expected"),
    [
        ({"title": "plain"}, {"COM-1": "UX Designer"}, True),
        ({"title": "plain"}, {"COM-1": "ux"}, True),
        ({"title": "plain"}, {"COM-1": "Oracle"}, False),
        ({"title": " UX: Improve dashboard"}, None, True),
        ({"title": "plain", "labels": ["UX"]}, None, True),
        ({"title": "plain", "labels": ["ux"]}, None, True),
        ({"title": "linux networking", "labels": []}, None, False),
        ({"title": "Add UX polish"}, None, True),
        ({}, None, False),
        ({"labels": 42}, None, False),
    ],
)
def test_is_ux_story(fields, feature_map, expected):
    assert _is_ux_story({"identifier": "COM-1", **fields}, feature_map) is expected


def test_is_ux_story_falls_back_to_labels_if_generator_fails():
    with patch("ux_story_generator.is_ux_story", side_effect=RuntimeError):
        assert _is_ux_story({"title": "plain", "labels": [" UX "]})


def test_order_ux_first_preserves_relative_order():
    active = [
        {"title": "Feature high", "priority": 1},
        {"title": "UX: high", "priority": 2},
        {"title": "Feature low", "priority": 3},
        {"title": "UX: low", "priority": 4},
    ]
    assert _order_ux_first(active) == [active[i] for i in (1, 3, 0, 2)]


class TestActiveStories:
    def test_filters_epics_and_done(self):
        items = [
            {
                "identifier": "COM-146",
                "title": "Epic",
                "parent": None,
                "state": "Backlog",
                "priority": None,
            },
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Backlog",
                "priority": 2,
            },
            {
                "identifier": "COM-150",
                "title": "S1.2",
                "parent": "COM-146",
                "state": "Done",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "S2.1",
                "parent": "COM-147",
                "state": "Backlog",
                "priority": 2,
            },
        ]
        ids = [a["identifier"] for a in _active_stories(items)]
        assert "COM-146" not in ids  # epic (has children) filtered out
        assert "COM-150" not in ids  # done filtered out
        assert ids == ["COM-149", "COM-152"]

    def test_sorts_by_priority(self):
        items = [
            {
                "identifier": "COM-155",
                "parent": "COM-148",
                "state": "Backlog",
                "priority": 3,
            },
            {
                "identifier": "COM-154",
                "parent": "COM-148",
                "state": "Backlog",
                "priority": 2,
            },
            {
                "identifier": "COM-156",
                "parent": "COM-148",
                "state": "Backlog",
                "priority": 3,
            },
        ]
        ids = [a["identifier"] for a in _active_stories(items)]
        assert ids == ["COM-154", "COM-155", "COM-156"]

    def test_in_progress_story_surfaces_for_resume(self):
        # Step 1 of the finisher resumes In Progress work; _active_stories must
        # keep surfacing an In Progress story (the coding-pickup gate in
        # suggest_next filters it out, but _active_stories itself must not).
        items = [
            {
                "identifier": "COM-160",
                "parent": "COM-148",
                "state": "In Progress",
                "priority": 1,
            },
        ]
        ids = [a["identifier"] for a in _active_stories(items)]
        assert ids == ["COM-160"]


class TestOrderFocusFirst:
    def test_no_focus_returns_unchanged_and_mapped(self):
        active = [
            {"identifier": "COM-A"},
            {"identifier": "COM-B"},
        ]

        with patch("po.get_active_focus_area", new=AsyncMock(return_value=None)):
            assert asyncio.run(_order_focus_first(active)) == (active, True, None)

    def test_explicit_feature_orders_first_and_mapped(self):
        active = [
            {"identifier": "COM-B"},
            {"identifier": "COM-A"},
        ]

        with (
            patch("po.get_active_focus_area", new=AsyncMock(return_value="PO area")),
            patch(
                "po.get_active_focus_feature",
                new=AsyncMock(return_value="Product Owner"),
            ),
            patch(
                "po.list_story_features",
                new=AsyncMock(
                    return_value={"COM-A": "Product Owner", "COM-B": "Oracle"}
                ),
            ),
        ):
            result = asyncio.run(_order_focus_first(active))

        assert result[0][0]["identifier"] == "COM-A"
        assert result[1] is True

    def test_alias_match_orders_first(self):
        active = [
            {"identifier": "COM-B"},
            {"identifier": "COM-A"},
        ]

        with (
            patch("po.get_active_focus_area", new=AsyncMock(return_value="PO")),
            patch("po.get_active_focus_feature", new=AsyncMock(return_value=None)),
            patch(
                "po.list_story_features",
                new=AsyncMock(
                    return_value={"COM-A": "Product Owner", "COM-B": "Oracle"}
                ),
            ),
        ):
            result = asyncio.run(_order_focus_first(active))

        assert result[0][0]["identifier"] == "COM-A"
        assert result[1] is True

    def test_unmapped_focus_returns_false(self):
        active = [
            {"identifier": "COM-A"},
            {"identifier": "COM-B"},
        ]

        with (
            patch(
                "po.get_active_focus_area",
                new=AsyncMock(return_value="Totally unknown focus"),
            ),
            patch("po.get_active_focus_feature", new=AsyncMock(return_value=None)),
            patch("po.list_story_features", new=AsyncMock()) as list_features,
        ):
            result = asyncio.run(_order_focus_first(active))

        assert result[0] == active
        assert result[1] is False
        list_features.assert_not_awaited()


@pytest.mark.parametrize(
    ("analysis", "expected"),
    [
        (None, False),
        ({}, False),
        ({"analysis_truncated": False}, False),
        ({"analysis_truncated": True}, True),
        ("bad", False),
        ([], False),
    ],
)
def test_analysis_is_truncated(analysis, expected):
    assert _analysis_is_truncated(analysis) is expected


class TestSuggestNext:
    def test_analysis_top_n(self):
        assert ANALYSIS_TOP_N == 5

    @pytest.mark.parametrize(("count", "truncated"), [(7, True), (2, False)])
    def test_returns_backlog_truncated_and_total_available(self, count, truncated):
        backlog = [
            {
                "identifier": f"COM-{149 + i}",
                "title": f"[admin] S1.{i + 1}" if i % 2 else f"S1.{i + 1}",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            }
            for i in range(count)
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.list_story_features", new=AsyncMock(return_value={})),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="Pick COM-149 next because..."),
            ),
            patch(
                "po.analysis_for_story",
                new=AsyncMock(
                    side_effect=[
                        None,
                        {"affected_files": ["a.py"]},
                        {"analysis_truncated": False},
                        {"analysis_truncated": True},
                        "bad",
                    ]
                ),
            ),
            patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
            patch("po.oracle_focus", new=AsyncMock(return_value={})),
            patch("po.get_allocations", new=AsyncMock(return_value=None)),
            patch("po.record_profile_usage", new=AsyncMock()),
        ):
            result = asyncio.run(suggest_next())

        assert result["total_available"] == count
        assert result["backlog_truncated"] is truncated
        stories = sorted(result["backlog"], key=lambda story: story["identifier"])
        assert len(stories) == min(count, ANALYSIS_TOP_N)
        assert [story["identifier"] for story in stories] == [
            story["identifier"] for story in backlog[:ANALYSIS_TOP_N]
        ]
        assert all("analysis_truncated" in story for story in stories)
        flags = [story["analysis_truncated"] for story in stories]
        expected_flags = [False, False, False, True, False]
        assert flags == expected_flags[:count]

    @staticmethod
    def _suggest_ranked_stories(
        priorities, *, allocations=None, tagged_id=None, rng=None
    ):
        backlog = [
            {
                "identifier": f"COM-{i}",
                "title": "[admin] Story" if f"COM-{i}" == tagged_id else "Story",
                "labels": ["profile:admin"] if f"COM-{i}" == tagged_id else [],
                "parent": "COM-146",
                "state": "Ready",
                "priority": priority,
            }
            for i, priority in enumerate(priorities, 100)
        ]
        analysis = AsyncMock(return_value={"affected_files": ["a.py"]})
        generate = AsyncMock(return_value="Pick COM-100 next because...")
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.list_story_features", new=AsyncMock(return_value={})),
            patch("po.generate_text", new=generate),
            patch("po.analysis_for_story", new=analysis),
            patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
            patch("po.oracle_focus", new=AsyncMock(return_value={})),
            patch("po.get_allocations", new=AsyncMock(return_value=allocations)),
            patch("po.record_profile_usage", new=AsyncMock()),
        ):
            result = asyncio.run(suggest_next(limit=20, rng=rng))

        return result, analysis, generate

    def test_suggest_next_gates_analysis_to_top_5_of_20_ranked_stories(self, caplog):
        with caplog.at_level(logging.INFO, logger="po"):
            result, analysis, generate = self._suggest_ranked_stories([2] * 20)

        ranked_ids = [f"COM-{i}" for i in range(100, 120)]
        assert analysis.await_count == 5
        assert [call.args[0]["identifier"] for call in analysis.await_args_list] == (
            ranked_ids[:5]
        )
        prompt = generate.await_args.args[0]
        analysis_block = prompt.split("Code-analysis signal per story", 1)[1]
        analysis_block = analysis_block.split("\n\n", 2)[1]
        assert [line.split(":", 1)[0] for line in analysis_block.splitlines()] == [
            f"- {identifier}" for identifier in ranked_ids[:5]
        ]

        backlog = result["backlog"]
        assert [story["identifier"] for story in backlog] == ranked_ids
        assert result["allocation_weighted"] is False
        for story in backlog[:5]:
            assert story["analysis_truncated"] is False
            assert story["analysis"] is not None
        for story in backlog[5:]:
            assert story["analysis_truncated"] is True
            assert story["analysis"] is None
            assert story["analysis_summary"] == ""
        assert any(
            record.name == "po"
            and record.levelno == logging.INFO
            and "code analysis truncated to top 5 of 20 ranked stories"
            in record.getMessage()
            for record in caplog.records
        )

    def test_suggest_next_no_truncation_log_within_top_5(self, caplog):
        with caplog.at_level(logging.INFO, logger="po"):
            result, analysis, _ = self._suggest_ranked_stories([2] * 3)

        assert analysis.await_count == 3
        assert [story["analysis_truncated"] for story in result["backlog"]] == [
            False
        ] * 3
        assert not any(
            record.name == "po" and "truncated" in record.getMessage()
            for record in caplog.records
        )

    def test_analysis_budget_guard_warns_on_sixth_call(self, caplog):
        po.reset_analysis_call_count()
        with (
            caplog.at_level(logging.WARNING, logger="po"),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        ):
            for i in range(6):
                asyncio.run(po._analysis_for_story_counted({"identifier": f"COM-{i}"}))

        assert po.get_analysis_call_count() == 6
        warnings = [
            record.getMessage()
            for record in caplog.records
            if record.name == "po" and record.levelno == logging.WARNING
        ]
        assert len(warnings) == 1
        assert "called 6 times in one refresh" in warnings[0]
        assert "budget 5" in warnings[0]

    def test_suggest_next_survives_analysis_for_story_failure(self, caplog):
        ranked_ids = [f"COM-{i}" for i in range(100, 105)]
        backlog = [
            {
                "identifier": identifier,
                "title": "Story",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            }
            for identifier in reversed(ranked_ids)
        ]
        with (
            caplog.at_level(logging.WARNING, logger="po"),
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.list_story_features", new=AsyncMock(return_value={})),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="Pick COM-100 next because..."),
            ),
            patch(
                "po.analysis_for_story",
                new=AsyncMock(side_effect=RuntimeError("analysis upstream down")),
            ),
            patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
            patch("po.oracle_focus", new=AsyncMock(return_value={})),
            patch("po.get_allocations", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_next(limit=20))

        assert [story["identifier"] for story in result["backlog"]] == ranked_ids
        for story in result["backlog"]:
            assert story["analysis"] is None
            assert story["analysis_summary"] == ""
            assert story["analysis_truncated"] is False
        assert any(
            record.name == "po"
            and record.levelno == logging.WARNING
            and "analysis upstream down" in record.getMessage()
            for record in caplog.records
        )

    def test_suggest_next_tail_ordering_preserved_with_weighted_pick(self):
        priorities = [3, 2, 4, 1] * 5
        tagged_id = "COM-118"
        result, _, _ = self._suggest_ranked_stories(
            priorities,
            allocations={"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            tagged_id=tagged_id,
            rng=random.Random(1),
        )

        ranked = sorted(enumerate(priorities, 100), key=lambda item: (item[1], item[0]))
        ranked_ids = [f"COM-{i}" for i, _ in ranked]
        tail_ids = ranked_ids[5:]
        assert tagged_id in tail_ids
        ranked_ids.remove(tagged_id)
        assert result["allocation_weighted"] is True
        backlog = result["backlog"]
        assert [story["identifier"] for story in backlog] == [tagged_id, *ranked_ids]
        assert all(
            story["analysis_truncated"] is (story["identifier"] in tail_ids)
            for story in backlog
        )

    def test_returns_recommendation_and_backlog(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "S2.1",
                "parent": "COM-147",
                "state": "Ready",
                "priority": 2,
            },
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="Pick COM-149 next because..."),
            ),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_next())

        assert result["recommendation"] == "Pick COM-149 next because..."
        assert result["backlog"][0]["identifier"] == "COM-149"
        assert result["backlog"][0]["epic"] == "COM-146"
        assert result["backlog"][0]["analysis"] is None
        assert result["backlog"][0]["analysis_summary"] == ""

    def test_reorders_recommended_story_first(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "S2.1",
                "parent": "COM-147",
                "state": "Ready",
                "priority": 2,
            },
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="Recommend **COM-152** next because..."),
            ),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_next())

        assert result["backlog"][0]["identifier"] == "COM-152"
        assert result["backlog"][1]["identifier"] == "COM-149"

    def test_no_match_leaves_order_unchanged(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "S2.1",
                "parent": "COM-147",
                "state": "Ready",
                "priority": 2,
            },
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="No clear pick right now."),
            ),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_next())

        assert result["backlog"][0]["identifier"] == "COM-149"

    def test_recommended_id_not_in_backlog_leaves_order_unchanged(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "S2.1",
                "parent": "COM-147",
                "state": "Ready",
                "priority": 2,
            },
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="Recommend COM-999 next"),
            ),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_next())

        assert result["backlog"][0]["identifier"] == "COM-149"

    def test_returns_analysis_per_story(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "S2.1",
                "parent": "COM-147",
                "state": "Ready",
                "priority": 2,
            },
        ]
        analysis = {"affected_files": ["a.py"], "risk": "low", "effort": "S"}
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="Pick COM-149 next because..."),
            ),
            patch("po.analysis_for_story", new=AsyncMock(side_effect=[analysis, None])),
        ):
            result = asyncio.run(suggest_next())

        assert (
            result["backlog"][0]["analysis_summary"] == "1 files / low risk / S effort"
        )
        assert result["backlog"][0]["analysis"]["risk"] == "low"

    def test_empty_backlog_returns_graceful(self):
        with patch("po.get_backlog", new=AsyncMock(return_value=[])):
            result = asyncio.run(suggest_next())

        assert "No unstarted" in result["recommendation"]
        assert result["backlog"] == []

    def test_orders_focus_feature_first(self):
        backlog = [
            {
                "identifier": "COM-B",
                "title": "Oracle story",
                "parent": "COM-EPIC",
                "state": "Ready",
                "priority": 1,
            },
            {
                "identifier": "COM-A",
                "title": "Product Owner story",
                "parent": "COM-EPIC",
                "state": "Ready",
                "priority": 4,
            },
        ]

        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.generate_text", new=AsyncMock(return_value="Pick COM-A next")),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
            patch(
                "po.get_active_focus_area",
                new=AsyncMock(return_value="Product Owner progress rollup"),
            ),
            patch(
                "po.list_story_features",
                new=AsyncMock(
                    return_value={"COM-A": "Product Owner", "COM-B": "Oracle"}
                ),
            ),
            patch("po.oracle_focus", new=AsyncMock(return_value={"focus": ""})),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_next())

        assert result["backlog"][0]["identifier"] == "COM-A"

    def test_sets_focus_mapped_false_when_unmapped(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "S2.1",
                "parent": "COM-147",
                "state": "Ready",
                "priority": 2,
            },
        ]

        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "po.get_active_focus_area",
                new=AsyncMock(return_value="Totally unknown focus"),
            ),
            patch("po.get_active_focus_feature", new=AsyncMock(return_value=None)),
            patch("po.generate_text", new=AsyncMock(return_value="Pick COM-149")),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
            patch("po.oracle_focus", new=AsyncMock(return_value={"focus": ""})),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_next())

        assert result["focus_mapped"] is False

    def test_weighted_pick_reorders_tagged_story_first(self):
        backlog = [
            {
                "identifier": "COM-A",
                "title": "Story A",
                "labels": ["profile:admin"],
                "parent": "COM-EPIC",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-B",
                "title": "Story B",
                "labels": ["profile:vimalmenon"],
                "parent": "COM-EPIC",
                "state": "Ready",
                "priority": 2,
            },
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.generate_text", new=AsyncMock(return_value="Recommend COM-B")),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
            patch(
                "po.get_allocations",
                new=AsyncMock(
                    return_value={
                        "admin": 95,
                        "vimalmenon": 3,
                        "completeautomate": 2,
                    }
                ),
            ),
        ):
            result = asyncio.run(suggest_next(rng=random.Random(0)))

        assert result["backlog"][0]["identifier"] == "COM-A"

    def test_unweighted_falls_back_to_llm_reorder(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "Story A",
                "parent": "COM-EPIC",
                "state": "Ready",
                "priority": 2,
            },
            {
                "identifier": "COM-152",
                "title": "Story B",
                "parent": "COM-EPIC",
                "state": "Ready",
                "priority": 2,
            },
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.generate_text", new=AsyncMock(return_value="Recommend COM-152")),
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
            patch(
                "po.get_allocations",
                new=AsyncMock(
                    return_value={
                        "admin": 20,
                        "vimalmenon": 30,
                        "completeautomate": 50,
                    }
                ),
            ),
        ):
            result = asyncio.run(suggest_next())

        assert result["backlog"][0]["identifier"] == "COM-152"


class TestUxFirstSuggestNext:
    @pytest.fixture(autouse=True)
    def _mock_suggestion_dependencies(self):
        with (
            patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
            patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
            patch("po.oracle_focus", new=AsyncMock(return_value={})),
            patch("po.get_allocations", new=AsyncMock(return_value=None)),
        ):
            yield

    @staticmethod
    def _story(identifier, title, priority, **fields):
        return {
            "identifier": identifier,
            "title": title,
            "priority": priority,
            "state": "Ready",
            "parent": "COM-100",
            **fields,
        }

    @staticmethod
    def _suggest(backlog, list_features, recommendation, **kwargs):
        generate_text = AsyncMock(return_value=recommendation)
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.list_story_features", new=list_features),
            patch("po.generate_text", new=generate_text),
        ):
            result = asyncio.run(suggest_next(**kwargs))
        list_features.assert_awaited_once()
        return (
            [story["identifier"] for story in result["backlog"]],
            generate_text.call_args.args[0],
        )

    @pytest.mark.parametrize(
        ("title", "labels", "feature_map"),
        [
            ("UX: improve navigation", [], {}),
            ("Make dashboard calmer", [], {"COM-2": "UX Designer"}),
            ("Polish spacing", ["ux"], {}),
        ],
    )
    def test_ux_story_ahead_of_higher_priority_feature(
        self, title, labels, feature_map
    ):
        backlog = [
            self._story("COM-1", "Core feature", 1),
            self._story("COM-2", title, 4, labels=labels),
        ]
        ids, prompt = self._suggest(
            backlog, AsyncMock(return_value=feature_map), "Recommend COM-1 next"
        )
        assert ids == ["COM-2", "COM-1"]
        assert "UX-first rule" in prompt and "ahead of any feature" in prompt

    def test_blocked_ux_story_not_promoted(self):
        backlog = [
            self._story("COM-1", "UX: blocked", 1, state="Blocked"),
            self._story("COM-2", "Core feature", 2),
        ]
        ids, prompt = self._suggest(
            backlog, AsyncMock(return_value={}), "Recommend COM-1 next"
        )
        assert ids == ["COM-2"]
        assert "UX-first rule" not in prompt

    def test_no_ux_backlog_order_unchanged(self):
        backlog = [
            self._story("COM-1", "Low feature", 4),
            self._story("COM-2", "Core feature", 1),
            self._story("COM-4", "Another feature", 3),
            self._story("COM-3", "Medium feature", 3),
        ]
        ids, prompt = self._suggest(
            backlog, AsyncMock(return_value={}), "Pick the most important story."
        )
        assert ids == ["COM-2", "COM-3", "COM-4", "COM-1"]
        assert "UX-first rule" not in prompt

    @pytest.mark.parametrize(
        ("title", "labels"),
        [("UX: fix spacing", []), ("Polish spacing", ["ux"])],
        ids=["title-prefix", "ux-label"],
    )
    def test_feature_map_failure_falls_back_to_ux_metadata(self, title, labels, caplog):
        backlog = [
            self._story("COM-1", "Core feature", 1),
            self._story("COM-2", title, 4, labels=labels),
        ]
        list_features = AsyncMock(side_effect=RuntimeError("clio unavailable"))
        with caplog.at_level(logging.WARNING):
            ids, _ = self._suggest(backlog, list_features, "Recommend COM-1")
        assert ids[0] == "COM-2"
        assert "failed to load story features" in caplog.text

    def test_ux_stories_sort_by_priority_among_themselves(self):
        backlog = [
            self._story("COM-1", "UX: low", 4),
            self._story("COM-2", "Core", 1),
            self._story("COM-3", "UX: high", 2),
            self._story("COM-4", "Adjust tokens", 3, labels=["ux"]),
        ]
        ids, _ = self._suggest(
            backlog, AsyncMock(return_value={}), "Recommend COM-1 next"
        )
        assert ids == ["COM-3", "COM-4", "COM-1", "COM-2"]

    def test_focus_reorders_within_ux_and_feature_groups(self):
        backlog = [
            self._story("COM-1", "Other feature", 1),
            self._story("COM-2", "Focus feature", 2),
            self._story("COM-3", "UX: other", 3),
            self._story("COM-4", "UX: focus", 4),
        ]
        list_features = AsyncMock(
            return_value={"COM-2": "Product Owner", "COM-4": "Product Owner"}
        )
        with (
            patch("po.get_active_focus_area", new=AsyncMock(return_value="PO")),
            patch("po.get_active_focus_feature", new=AsyncMock(return_value=None)),
        ):
            ids, _ = self._suggest(backlog, list_features, "Recommend COM-2 next")
        assert ids == ["COM-4", "COM-3", "COM-2", "COM-1"]

    def test_weighted_pick_cannot_promote_feature_over_ux(self):
        backlog = [
            {
                **self._story("COM-1", "Core feature", 1),
                "labels": ["profile:admin"],
            },
            self._story("COM-2", "UX: spacing", 4),
        ]
        allocations = {"admin": 95, "vimalmenon": 3, "completeautomate": 2}
        with patch("po.get_allocations", new=AsyncMock(return_value=allocations)):
            ids, _ = self._suggest(
                backlog,
                AsyncMock(return_value={}),
                "Recommend COM-1",
                rng=random.Random(0),
            )
        assert ids == ["COM-2", "COM-1"]

    def test_only_ready_stories_are_suggested(self):
        missing_state = self._story("COM-8", "Missing state", 1)
        del missing_state["state"]
        backlog = [
            self._story("COM-1", "First ready story", 4),
            self._story("COM-2", "Todo story", 1, state="Todo"),
            self._story("COM-3", "Backlog story", 1, state="Backlog"),
            self._story("COM-4", "Pending story", 1, state="Pending"),
            self._story("COM-5", "Grooming story", 1, state="Grooming"),
            self._story("COM-6", "In-progress story", 1, state="In Progress"),
            self._story("COM-7", "Story with null state", 1, state=None),
            missing_state,
            self._story("COM-9", "Second ready story", 4),
        ]

        ids, _ = self._suggest(backlog, AsyncMock(return_value={}), "Pick COM-1 next")

        # Only Ready stories are pickable for coding; Todo/Backlog/Pending/
        # Grooming/In Progress and missing/None state all fail closed.
        assert ids == ["COM-1", "COM-9"]

    def test_todo_only_backlog_returns_no_pick(self):
        backlog = [self._story("COM-1", "Todo story", 1, state="Todo")]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.list_story_features", new=AsyncMock(return_value={})),
            patch("po.generate_text", new=AsyncMock()) as generate_text,
        ):
            result = asyncio.run(suggest_next())

        assert result["backlog"] == []
        generate_text.assert_not_awaited()

    def test_default_limit_is_five(self):
        backlog = [
            self._story(f"COM-{index}", f"Story {index}", index)
            for index in range(20, 0, -1)
        ]
        ids, _ = self._suggest(backlog, AsyncMock(return_value={}), "Pick one.")
        assert len(ids) == 5
        assert ids == ["COM-1", "COM-2", "COM-3", "COM-4", "COM-5"]

    def test_limit_20_returns_top_20_in_priority_order(self):
        backlog = [
            self._story(f"COM-{index}", f"Story {index}", index)
            for index in range(25, 0, -1)
        ]
        ids, _ = self._suggest(
            backlog, AsyncMock(return_value={}), "Pick one.", limit=20
        )
        assert len(ids) == 20
        assert ids == [f"COM-{index}" for index in range(1, 21)]


class TestSuggestImprovements:
    def test_returns_improvements(self):
        backlog = [
            {
                "identifier": "COM-149",
                "title": "S1.1",
                "parent": "COM-146",
                "state": "Backlog",
                "priority": 2,
            },
        ]
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch(
                "po.generate_text",
                new=AsyncMock(
                    return_value='[{"title":"Add X","description":"desc","priority":3}]'
                ),
            ),
        ):
            result = asyncio.run(suggest_improvements())

        assert result["improvements"] == [
            {"title": "Add X", "description": "desc", "priority": 3}
        ]


class TestDetectDrift:
    def test_returns_findings(self):
        articles = [{"id": "complete-automate", "title": "Overview", "content": "..."}]
        with (
            patch("po.search_articles", new=AsyncMock(return_value=articles)),
            patch("po.get_backlog", new=AsyncMock(return_value=[])),
            patch(
                "po.generate_text",
                new=AsyncMock(return_value="1. overview — stale -> fix"),
            ),
        ):
            result = asyncio.run(detect_drift())

        assert result["findings"] == "1. overview — stale -> fix"


class TestCreateStory:

    def test_create_story_attaches_the_profile_label(self, split_store):
        with (
            patch(
                "po.create_issue",
                new=AsyncMock(return_value={"identifier": "COM-170", "url": "u"}),
            ) as create_mock,
            patch(
                "po.review_story",
                new=AsyncMock(return_value={}),
            ) as review_mock,
        ):
            asyncio.run(create_story("Profile story", "desc", 2, profile="vimalmenon"))

        assert create_mock.await_args.args[4] == ["profile:vimalmenon"]
        assert review_mock.await_args.args[0]["labels"] == ["profile:vimalmenon"]

    def test_create_story_defaults_the_profile_label_by_quota(self, split_store):
        with (
            patch(
                "po.get_allocations",
                new=AsyncMock(
                    return_value={
                        "admin": 20,
                        "vimalmenon": 30,
                        "completeautomate": 50,
                    }
                ),
            ),
            patch("po.get_backlog", new=AsyncMock(return_value=[])),
            patch(
                "po.create_issue",
                new=AsyncMock(return_value={"identifier": "COM-171", "url": "u"}),
            ) as create_mock,
            patch(
                "po.review_and_refine_story",
                new=AsyncMock(
                    return_value={"title": "Untagged story", "description": "desc"}
                ),
            ),
        ):
            asyncio.run(create_story("Untagged story", "desc", 3))

        assert create_mock.await_args.args[4] == ["profile:completeautomate"]

    def test_create_story_rejects_an_unknown_profile(self, split_store):
        with (
            patch("po.create_issue", new=AsyncMock()) as create_mock,
            patch(
                "po.review_and_refine_story",
                new=AsyncMock(return_value={"title": "Bad", "description": "desc"}),
            ),
        ):
            with pytest.raises(ProfileLabelError):
                asyncio.run(create_story("Bad", "desc", 2, profile="mobile"))

        create_mock.assert_not_awaited()

    def test_creates_issue(self, split_store):
        with (
            patch(
                "po.create_issue",
                new=AsyncMock(return_value={"identifier": "COM-157", "url": "u"}),
            ),
            patch(
                "po.review_and_refine_story",
                new=AsyncMock(
                    return_value={"title": "New feature", "description": "desc"}
                ),
            ),
        ):
            result = asyncio.run(create_story("New feature", "desc", 2, "COM-146"))

        assert result["identifier"] == "COM-157"

    def test_state_transitions_after_create(self, split_store):
        with (
            patch(
                "po.create_issue",
                new=AsyncMock(return_value={"identifier": "COM-157", "url": "u"}),
            ),
            patch(
                "po.review_and_refine_story",
                new=AsyncMock(
                    return_value={"title": "New feature", "description": "desc"}
                ),
            ),
            patch(
                "po.update_state",
                new=AsyncMock(
                    return_value={"identifier": "COM-157", "state": "In Progress"}
                ),
            ) as update_mock,
        ):
            result = asyncio.run(
                create_story("New feature", "desc", 2, "COM-146", state="In Progress")
            )

        assert result["identifier"] == "COM-157"
        assert result["state"] == "In Progress"
        update_mock.assert_awaited_once_with("COM-157", "In Progress")

    def test_invalid_state_raises(self):
        with (
            patch(
                "po.create_issue", new=AsyncMock(return_value={"identifier": "COM-157"})
            ),
            patch(
                "po.review_and_refine_story",
                new=AsyncMock(
                    return_value={"title": "New feature", "description": "desc"}
                ),
            ),
        ):
            with pytest.raises(UpstreamError):
                asyncio.run(create_story("New feature", state="Nonsense"))

    def test_no_state_does_not_transition(self):
        with (
            patch(
                "po.create_issue", new=AsyncMock(return_value={"identifier": "COM-157"})
            ),
            patch(
                "po.review_and_refine_story",
                new=AsyncMock(
                    return_value={"title": "New feature", "description": "desc"}
                ),
            ),
            patch("po.update_state", new=AsyncMock()) as update_mock,
        ):
            asyncio.run(create_story("New feature"))

        update_mock.assert_not_called()


def test_format_review_block_includes_suggestions():
    result = _format_review_block(
        {
            "ui_suggestions": ["u1"],
            "technical_suggestions": ["t1"],
            "feasibility": "high",
            "risk": "low",
            "test_strategy": "mock",
            "notes": "n",
        }
    )

    assert "## Apollo review" in result
    assert "**UI/UX suggestions:**" in result
    assert "- u1" in result
    assert "**Technical suggestions:**" in result
    assert "- t1" in result
    assert "**Feasibility:** high" in result
    assert "**Risk:** low" in result
    assert "**Test strategy:** mock" in result
    assert "**Notes:** n" in result


def test_format_review_block_flags_missing_planning_benefit():
    result = _format_review_block(
        {
            "ui_suggestions": [],
            "technical_suggestions": [],
            "feasibility": "high",
            "risk": "low",
            "test_strategy": "",
            "notes": "",
            "planning_benefit_quantified": False,
            "planning_benefit_warning": "Planning benefit not quantified",
        }
    )

    assert "**Planning benefit:** Planning benefit not quantified" in result


def test_review_and_refine_story_folds_block_into_description():
    with patch(
        "po.review_story",
        new=AsyncMock(
            return_value={
                "ui_suggestions": ["u"],
                "technical_suggestions": [],
                "feasibility": "high",
                "risk": "low",
                "affected_files": [],
                "test_strategy": "",
                "notes": "",
            }
        ),
    ):
        result = asyncio.run(
            review_and_refine_story({"title": "T", "description": "D"})
        )

    assert result["description"].startswith("D")
    assert "## Apollo review" in result["description"]
    assert "- u" in result["description"]


def test_review_and_refine_story_fails_soft_on_apollo_error():
    with patch(
        "po.review_story",
        new=AsyncMock(side_effect=Exception("boom")),
    ):
        result = asyncio.run(
            review_and_refine_story({"title": "T", "description": "D"})
        )

    assert result == {"title": "T", "description": "D"}


def test_create_story_persists_apollo_review_block(split_store):
    with (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(
                return_value={
                    "title": "New feature",
                    "description": "desc\n\n## Apollo review\n**Risk:** low",
                }
            ),
        ),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-157", "url": "u"}),
        ) as create_mock,
    ):
        asyncio.run(create_story("New feature", "desc", 2, "COM-146"))

    assert "## Apollo review" in create_mock.await_args.args[1]


def test_create_story_fails_soft_when_review_errors(split_store):
    with (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(return_value={"title": "New feature", "description": "desc"}),
        ),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-157", "url": "u"}),
        ) as create_mock,
    ):
        result = asyncio.run(create_story("New feature", "desc", 2, "COM-146"))

    assert result["identifier"] == "COM-157"
    create_mock.assert_awaited_once()


class TestCreateStoryFromInput:
    def test_generates_and_creates(self):
        with (
            patch(
                "po.get_allocations",
                new=AsyncMock(
                    return_value={
                        "admin": 20,
                        "vimalmenon": 30,
                        "completeautomate": 50,
                    }
                ),
            ),
            patch("po.get_backlog", new=AsyncMock(return_value=[])),
            patch("po.get_article", new=AsyncMock(return_value={"content": ""})),
            patch(
                "po.generate_text",
                new=AsyncMock(
                    return_value='{"title":"Dark mode","description":"Add a toggle","priority":2}'
                ),
            ),
            patch(
                "po.create_issue",
                new=AsyncMock(return_value={"identifier": "COM-161", "url": "u"}),
            ) as create_mock,
        ):
            result = asyncio.run(create_story_from_input("add dark mode to admin"))

        assert result["identifier"] == "COM-161"
        assert result["title"] == "Dark mode"
        assert result["priority"] == 2
        create_mock.assert_called_once_with(
            "Dark mode", "Add a toggle", 2, labels=["profile:completeautomate"]
        )

    def test_malformed_json_falls_back_to_input(self):
        with (
            patch(
                "po.get_allocations",
                new=AsyncMock(
                    return_value={
                        "admin": 20,
                        "vimalmenon": 30,
                        "completeautomate": 50,
                    }
                ),
            ),
            patch("po.get_backlog", new=AsyncMock(return_value=[])),
            patch("po.get_article", new=AsyncMock(return_value={"content": ""})),
            patch("po.generate_text", new=AsyncMock(return_value="not json")),
            patch(
                "po.create_issue", new=AsyncMock(return_value={"identifier": "COM-162"})
            ) as create_mock,
        ):
            result = asyncio.run(create_story_from_input("build a thing"))

        assert result["title"] == "build a thing"
        assert result["priority"] == 3
        create_mock.assert_called_once_with(
            "build a thing", "", 3, labels=["profile:completeautomate"]
        )


class TestStoryStructureRulePrompts:
    def test_rule_constant_states_three_requirements(self):
        from po import _STORY_STRUCTURE_RULE

        lowered = _STORY_STRUCTURE_RULE.lower()
        assert "acceptance criteria" in lowered
        assert "main story" in lowered
        assert "sub-story" in lowered
        assert "parent" in lowered
        assert "in review" in lowered
        assert "sign-off" in lowered

    def test_suggest_story_prompt_contains_rule(self):
        from po import _STORY_STRUCTURE_RULE

        with (
            patch("po.get_backlog", new=AsyncMock(return_value=[])),
            patch("po.get_article", new=AsyncMock(return_value={"content": ""})),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
            patch(
                "po.generate_text",
                new=AsyncMock(
                    return_value='{"title":"","description":"","priority":2}'
                ),
            ) as generate_mock,
        ):
            asyncio.run(po.suggest_story())

        prompt = generate_mock.await_args.args[0]
        assert _STORY_STRUCTURE_RULE in prompt

    def test_create_story_from_input_prompt_contains_rule(self):
        from po import _STORY_STRUCTURE_RULE

        with (
            patch("po.get_article", new=AsyncMock(return_value={"content": ""})),
            patch(
                "po.generate_text",
                new=AsyncMock(
                    return_value='{"title":"Dark mode","description":"Add a toggle","priority":2}'
                ),
            ) as generate_mock,
            patch(
                "po.create_issue",
                new=AsyncMock(return_value={"identifier": "COM-161", "url": "u"}),
            ),
        ):
            asyncio.run(po.create_story_from_input("add dark mode to admin"))

        prompt = generate_mock.await_args.args[0]
        assert _STORY_STRUCTURE_RULE in prompt


class TestPoScopeRulePrompts:
    """The Product Owner is story level only — code level is the Code Analyst's call."""

    def test_scope_rule_constant_separates_story_and_code_level(self):
        from po import _PO_SCOPE_RULE

        lowered = _PO_SCOPE_RULE.lower()
        assert "story-level" in lowered
        assert "code-level" in lowered
        assert "code analyst" in lowered
        assert "acceptance criteria" in lowered

    def test_suggest_story_prompt_contains_scope_rule(self):
        from po import _PO_SCOPE_RULE

        with (
            patch("po.get_backlog", new=AsyncMock(return_value=[])),
            patch("po.get_article", new=AsyncMock(return_value={"content": ""})),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
            patch(
                "po.generate_text",
                new=AsyncMock(
                    return_value='{"title":"","description":"","priority":2}'
                ),
            ) as generate_mock,
        ):
            asyncio.run(po.suggest_story())

        assert _PO_SCOPE_RULE in generate_mock.await_args.args[0]

    def test_create_story_from_input_prompt_contains_scope_rule(self):
        from po import _PO_SCOPE_RULE

        with (
            patch("po.get_article", new=AsyncMock(return_value={"content": ""})),
            patch(
                "po.generate_text",
                new=AsyncMock(
                    return_value='{"title":"Dark mode","description":"Add a toggle","priority":2}'
                ),
            ) as generate_mock,
            patch(
                "po.create_issue",
                new=AsyncMock(return_value={"identifier": "COM-161", "url": "u"}),
            ),
        ):
            asyncio.run(po.create_story_from_input("add dark mode to admin"))

        assert _PO_SCOPE_RULE in generate_mock.await_args.args[0]

    def test_suggest_improvements_prompt_contains_scope_rule(self):
        from po import _PO_SCOPE_RULE

        with (
            patch("po.get_backlog", new=AsyncMock(return_value=[])),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
            patch(
                "po.generate_text", new=AsyncMock(return_value="[]")
            ) as generate_mock,
        ):
            asyncio.run(po.suggest_improvements())

        assert _PO_SCOPE_RULE in generate_mock.await_args.args[0]


class TestDecide:
    def test_approve_creates_story_and_records(self):
        with (
            patch(
                "po.create_issue", new=AsyncMock(return_value={"identifier": "COM-160"})
            ),
            patch("po.record_decision", new=AsyncMock()),
        ):
            result = asyncio.run(decide("Title", "desc", 2, "approved"))

        assert result["decision"] == "approved"
        assert result["identifier"] == "COM-160"

    def test_deny_does_not_create_story(self):
        with (
            patch("po.create_issue", new=AsyncMock()) as create_mock,
            patch("po.record_decision", new=AsyncMock()),
        ):
            result = asyncio.run(decide("Title", "desc", None, "denied"))

        create_mock.assert_not_called()
        assert result["identifier"] is None
        assert result["decision"] == "denied"

    def test_postponed_does_not_create_story(self):
        with (
            patch("po.create_issue", new=AsyncMock()) as create_mock,
            patch("po.record_decision", new=AsyncMock()),
        ):
            result = asyncio.run(decide("Title", decision="postponed"))

        create_mock.assert_not_called()
        assert result["decision"] == "postponed"


class TestRecordDecision:
    def test_appends_to_existing_article(self):
        with (
            patch(
                "po.get_article",
                new=AsyncMock(
                    return_value={"content": "# Product Owner Decisions\n\n- old"}
                ),
            ),
            patch("po.put_wiki_article", new=AsyncMock()) as put_mock,
        ):
            asyncio.run(record_decision("New idea", "approved", "desc"))

        assert put_mock.called
        saved_id, saved_content = put_mock.call_args[0][0], put_mock.call_args[0][2]
        assert saved_id == "product-decisions"
        assert "New idea" in saved_content
        assert "- old" in saved_content

    def test_creates_article_when_missing(self):
        with (
            patch("po.get_article", new=AsyncMock(side_effect=UpstreamError("404"))),
            patch("po.put_wiki_article", new=AsyncMock()) as put_mock,
        ):
            asyncio.run(record_decision("New idea", "denied"))

        assert put_mock.called


class TestDecideNext:
    def test_pick_moves_state_and_records(self):
        with (
            patch(
                "po.get_issue",
                new=AsyncMock(return_value={"title": "Title", "state": "Backlog"}),
            ),
            patch("po._require_ready", new=AsyncMock()),
            patch(
                "po.update_state",
                new=AsyncMock(return_value={"identifier": "COM-127", "state": "Ready"}),
            ) as up,
            patch("po.record_decision", new=AsyncMock()),
        ):
            result = asyncio.run(decide_next("COM-127", "Title", "pick"))
        up.assert_called_once_with("COM-127", "Ready")
        assert result["decision"] == "pick"
        assert result["identifier"] == "COM-127"

    def test_later_does_not_move_state(self):
        with (
            patch("po.update_state", new=AsyncMock()) as up,
            patch("po.record_decision", new=AsyncMock()),
        ):
            result = asyncio.run(decide_next("COM-127", "Title", "later"))
        up.assert_not_called()
        assert result["decision"] == "later"

    def test_pick_soft_fails_when_move_errors(self):
        """A failed state move must not raise — it logs a warning and still records."""
        from athena_client import UpstreamError

        with (
            patch(
                "po.get_issue",
                new=AsyncMock(return_value={"title": "Title", "state": "Backlog"}),
            ),
            patch("po._require_ready", new=AsyncMock()),
            patch(
                "po.update_state",
                new=AsyncMock(side_effect=UpstreamError("linear down")),
            ) as update,
            patch("po.record_decision", new=AsyncMock()) as rec,
        ):
            result = asyncio.run(decide_next("COM-127", "Title", "pick"))
        # fail-soft: returns normally, decision still recorded
        assert result["decision"] == "pick"
        update.assert_awaited_once_with("COM-127", "Ready")
        rec.assert_awaited_once()


class TestCancelDeleteStory:
    def test_delete_story(self):
        with patch(
            "po.delete_issue",
            new=AsyncMock(return_value={"identifier": "COM-127", "deleted": True}),
        ) as di:
            result = asyncio.run(delete_story("COM-127"))
        di.assert_called_once_with("COM-127")
        assert result == {"identifier": "COM-127", "deleted": True}

    @pytest.mark.parametrize("usage_error", [None, RuntimeError("clio unavailable")])
    def test_pick_story(self, usage_error, caplog):
        with (
            patch(
                "po.get_issue",
                new=AsyncMock(
                    return_value={
                        "identifier": "COM-127",
                        "title": "X",
                        "state": "Backlog",
                    }
                ),
            ),
            patch("po._require_ready", new=AsyncMock()),
            patch(
                "po.update_state",
                new=AsyncMock(return_value={"identifier": "COM-127", "state": "Ready"}),
            ) as up,
            patch("po._auto_assign_story", new=AsyncMock()),
            patch("po._record_agent", new=AsyncMock()),
            patch("po._audit", new=AsyncMock()),
            patch(
                "po.record_active_profile_usage", new=AsyncMock(side_effect=usage_error)
            ) as record_usage,
        ):
            result = asyncio.run(pick_story("COM-127"))
        up.assert_called_once_with("COM-127", "Ready")
        record_usage.assert_awaited_once_with("po_pick")
        assert result == {"identifier": "COM-127", "state": "Ready"}
        if usage_error:
            assert (
                "scope profile usage recording failed: clio unavailable" in caplog.text
            )


class TestDigest:
    def test_aggregates(self):
        with (
            patch(
                "po.suggest_next",
                new=AsyncMock(return_value={"recommendation": "next", "backlog": []}),
            ),
            patch(
                "po.suggest_improvements",
                new=AsyncMock(
                    return_value={
                        "improvements": [
                            {"title": "Add X", "description": "", "priority": 3}
                        ]
                    }
                ),
            ),
            patch("po.detect_drift", new=AsyncMock(return_value={"findings": "drift"})),
        ):
            result = asyncio.run(digest())

        assert result["next"] == "next"
        assert result["improvements"] == "1. **Add X** (Medium) — "
        assert result["drift"] == "drift"


class TestParseImprovements:
    def test_parses_json_array(self):
        text = '[{"title":"A","description":"d","priority":3,"planning_benefit":"faster triage"}]'
        assert _parse_improvements(text) == [
            {
                "title": "A",
                "description": "d",
                "priority": 3,
                "planning_benefit": "faster triage",
            }
        ]

    def test_strips_code_fence(self):
        text = '```json\n[{"title":"A"}]\n```'
        assert _parse_improvements(text) == [{"title": "A"}]

    def test_invalid_returns_empty(self):
        assert _parse_improvements("not json") == []


class TestActiveStoriesExcludeBlocked:
    def test_blocked_story_is_excluded(self):
        items = [
            {
                "identifier": "COM-900",
                "title": "t",
                "parent": "COM-100",
                "state": "Blocked",
                "priority": 2,
            }
        ]
        assert _active_stories(items) == []

    def test_active_story_retained(self):
        items = [
            {
                "identifier": "COM-901",
                "title": "t",
                "parent": "COM-100",
                "state": "Todo",
                "priority": 2,
            }
        ]
        ids = [a["identifier"] for a in _active_stories(items)]
        assert ids == ["COM-901"]

    def test_mixed_list_keeps_only_non_blocked(self):
        items = [
            {
                "identifier": "COM-902",
                "title": "t",
                "parent": "COM-100",
                "state": "Blocked",
                "priority": 2,
            },
            {
                "identifier": "COM-903",
                "title": "t",
                "parent": "COM-100",
                "state": "Todo",
                "priority": 2,
            },
            {
                "identifier": "COM-904",
                "title": "t",
                "parent": "COM-100",
                "state": "In Progress",
                "priority": 2,
            },
            {
                "identifier": "COM-905",
                "title": "t",
                "parent": "COM-100",
                "state": "Done",
                "priority": 2,
            },
        ]
        ids = [a["identifier"] for a in _active_stories(items)]
        assert ids == ["COM-903", "COM-904"]

    def test_story_without_parent_is_included(self):
        items = [
            {
                "identifier": "COM-906",
                "title": "t",
                "parent": None,
                "state": "Todo",
                "priority": 2,
            }
        ]
        assert [story["identifier"] for story in _active_stories(items)] == ["COM-906"]

    def test_parent_of_others_is_excluded(self):
        items = [
            {
                "identifier": "COM-907",
                "title": "epic",
                "parent": None,
                "state": "Backlog",
                "priority": 1,
            },
            {
                "identifier": "COM-908",
                "title": "child",
                "parent": "COM-907",
                "state": "Todo",
                "priority": 2,
            },
        ]
        assert "COM-907" not in [
            story["identifier"] for story in _active_stories(items)
        ]

    def test_each_unpickable_state_is_excluded(self):
        items = [
            {
                "identifier": f"COM-{index}",
                "title": state,
                "parent": None,
                "state": state,
                "priority": 2,
            }
            for index, state in enumerate(
                ["Done", "Canceled", "Duplicate", "Blocked"], start=910
            )
        ]
        assert _active_stories(items) == []

    def test_childless_story_emits_warning(self):
        items = [
            {
                "identifier": "COM-914",
                "title": "Possible empty epic",
                "parent": None,
                "state": "Todo",
                "priority": 2,
            }
        ]
        with patch("po.logger.warning") as warn:
            stories = _active_stories(items)

        assert [story["identifier"] for story in stories] == ["COM-914"]
        warn.assert_called_once()
        assert "COM-914" in warn.call_args.args[-1]


class TestProposalDedup:
    def test_normalize_tokens_drops_stopwords(self):
        assert _normalize_title_tokens("Build the scope Update API") == {
            "scope",
            "update",
            "api",
        }

    def test_duplicate_detected_for_scope_api(self):
        assert _is_duplicate_title(
            "Build scope update API with validation",
            ["Add scope update API endpoints"],
        )

    def test_duplicate_detected_for_audit_log(self):
        assert _is_duplicate_title(
            "Add scope change audit log and diff view",
            ["Add scope change audit log and notifications"],
        )

    def test_non_duplicate_for_unrelated(self):
        assert not _is_duplicate_title(
            "Add dark mode toggle to settings",
            ["Add scope update API endpoints"],
        )

    def test_short_title_not_duplicate(self):
        assert not _is_duplicate_title("Fix", ["Fix bug in upload"])

    def test_suggest_improvements_filters_duplicates(self):
        backlog = [
            {
                "identifier": "COM-1",
                "title": "Add scope update API endpoints",
                "parent": "COM-1",
                "state": "Backlog",
                "priority": 2,
            }
        ]
        response = (
            '[{"title":"Build scope update API with validation","description":"d","priority":3},'
            '{"title":"Add dark mode toggle","description":"d","priority":3,'
            '"planning_benefit":"clearer roadmap visibility"}]'
        )
        with (
            patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
            patch("po.generate_text", new=AsyncMock(return_value=response)),
            patch("po.get_focus", new=AsyncMock(return_value=None)),
        ):
            result = asyncio.run(suggest_improvements())

        assert result["improvements"] == [
            {
                "title": "Add dark mode toggle",
                "description": "d",
                "priority": 3,
                "planning_benefit": "clearer roadmap visibility",
            }
        ]


class TestFindDuplicateStories:
    def test_returns_ranked_duplicates(self):
        backlog = [
            {
                "identifier": "COM-1",
                "title": "Build scope update API with validation",
                "description": "",
                "state": "Backlog",
                "priority": 3,
                "url": "u1",
            },
            {
                "identifier": "COM-2",
                "title": "Add scope update API endpoints",
                "description": "",
                "state": "Todo",
                "priority": 2,
                "url": "u2",
            },
            {
                "identifier": "COM-3",
                "title": "Add dark mode toggle",
                "description": "",
                "state": "Backlog",
                "priority": 3,
                "url": "u3",
            },
        ]
        with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
            result = asyncio.run(
                find_duplicate_stories("Add scope update API endpoints")
            )

        suggestions = result["suggestions"]
        assert suggestions
        assert suggestions[0]["title"] == "Add scope update API endpoints"
        assert all(suggestion["score"] >= 0.5 for suggestion in suggestions)
        assert all(
            {
                "identifier",
                "title",
                "state",
                "priority",
                "url",
                "score",
            }
            <= suggestion.keys()
            for suggestion in suggestions
        )
        assert [suggestion["score"] for suggestion in suggestions] == sorted(
            (suggestion["score"] for suggestion in suggestions), reverse=True
        )

    def test_no_duplicates_for_unrelated_title(self):
        backlog = [
            {
                "identifier": "COM-1",
                "title": "Add scope update API endpoints",
                "description": "",
                "state": "Backlog",
                "priority": 3,
                "url": "u1",
            },
            {
                "identifier": "COM-2",
                "title": "Improve dashboard charts",
                "description": "",
                "state": "Todo",
                "priority": 2,
                "url": "u2",
            },
        ]
        with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
            result = asyncio.run(find_duplicate_stories("Fix login bug on mobile"))

        assert result == {"suggestions": []}

    def test_short_title_returns_empty(self):
        with patch("po.get_backlog", new=AsyncMock()) as get_backlog:
            result = asyncio.run(find_duplicate_stories("Fix"))

        assert result == {"suggestions": []}
        get_backlog.assert_awaited_once()

    def test_respects_limit(self):
        backlog = [
            {
                "identifier": f"COM-{index}",
                "title": f"Build scope update API endpoint {index}",
                "description": "",
                "state": "Backlog",
                "priority": 3,
                "url": f"u{index}",
            }
            for index in range(1, 7)
        ]
        with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
            result = asyncio.run(
                find_duplicate_stories(
                    "Add scope update API endpoints",
                    limit=3,
                )
            )

        assert len(result["suggestions"]) == 3

    def test_missing_fields_do_not_raise(self):
        backlog = [
            {
                "identifier": "COM-1",
                "title": "Build scope update API",
            }
        ]
        with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
            result = asyncio.run(
                find_duplicate_stories("Add scope update API endpoints")
            )

        suggestions = result["suggestions"]
        assert suggestions
        assert set(suggestions[0]) == {
            "identifier",
            "title",
            "state",
            "priority",
            "url",
            "score",
            "similarity",
            "reason",
        }

    def test_skips_low_signal_and_unrelated_items(self):
        backlog = [
            {"identifier": "COM-1", "title": None},
            {"identifier": "COM-2", "title": "Fix"},
            {
                "identifier": "COM-3",
                "title": "Add scope update dark mode toggle",
            },
            {
                "identifier": "COM-4",
                "title": "Add scope update API endpoints",
            },
        ]
        with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
            result = asyncio.run(
                find_duplicate_stories("Add scope update API endpoints and validation")
            )

        assert len(result["suggestions"]) == 1
        assert result["suggestions"][0]["title"] == "Add scope update API endpoints"
