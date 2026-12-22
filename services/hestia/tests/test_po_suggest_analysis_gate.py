import asyncio
import random
from unittest.mock import AsyncMock, patch

import po


def _run_suggest_next(
    priorities, *, feature_map=None, allocations=None, tagged_id=None, rng=None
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
    # An explicit recommendation ID would reorder the unweighted backlog.
    generate = AsyncMock(
        return_value=(
            "Pick COM-100 next because..." if allocations else "Pick the top story."
        )
    )
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value=feature_map or {})),
        patch("po.generate_text", new=generate),
        patch("po.analysis_for_story", new=analysis),
        patch(
            "po.get_active_focus_area",
            new=AsyncMock(return_value="Product Owner area" if feature_map else None),
        ),
        patch(
            "po.get_active_focus_feature",
            new=AsyncMock(return_value="Product Owner" if feature_map else None),
        ),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=AsyncMock(return_value=allocations)),
        patch("po.record_profile_usage", new=AsyncMock()),
    ):
        result = asyncio.run(po.suggest_next(limit=20, rng=rng))

    return result, analysis, generate


def test_focus_first_tail_preserves_priority_order_and_flags_without_weighting():
    priorities = [3, 2, 4, 1] * 5
    feature_map = {
        "COM-110": "Product Owner",
        "COM-116": "Product Owner",
        "COM-118": "Product Owner",
    }
    ranked = sorted(enumerate(priorities, 100), key=lambda item: (item[1], item[0]))
    base = [f"COM-{i}" for i, _ in ranked]
    focus_ids = [identifier for identifier in base if identifier in feature_map]
    expected_order = focus_ids + [
        identifier for identifier in base if identifier not in feature_map
    ]

    result, analysis, _ = _run_suggest_next(priorities, feature_map=feature_map)

    assert analysis.await_count == 5
    analyzed_ids = [call.args[0]["identifier"] for call in analysis.await_args_list]
    assert analyzed_ids == expected_order[:5]
    assert result["focus_mapped"] is True
    assert result["allocation_weighted"] is False
    backlog = result["backlog"]
    assert [story["identifier"] for story in backlog] == expected_order
    for index, story in enumerate(backlog):
        assert story["analysis_truncated"] is (index >= 5)
        assert (story["analysis"] is None) is (index >= 5)
        if index >= 5:
            assert story["analysis_summary"] == ""


def test_weighted_pick_from_tail_keeps_focus_priority_tail_order_and_flags():
    priorities = [3, 2, 4, 1] * 5
    feature_map = {"COM-110": "Product Owner", "COM-116": "Product Owner"}
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    tagged_id = "COM-112"
    ranked = sorted(enumerate(priorities, 100), key=lambda item: (item[1], item[0]))
    base = [f"COM-{i}" for i, _ in ranked]
    focus_ids = [identifier for identifier in base if identifier in feature_map]
    expected_order = focus_ids + [
        identifier for identifier in base if identifier not in feature_map
    ]
    pre_weight_first5 = expected_order[:5]
    assert tagged_id in expected_order[5:]

    result, analysis, _ = _run_suggest_next(
        priorities,
        feature_map=feature_map,
        allocations=allocations,
        tagged_id=tagged_id,
        rng=random.Random(1),
    )

    assert analysis.await_count == 5
    analyzed_ids = [call.args[0]["identifier"] for call in analysis.await_args_list]
    assert analyzed_ids == pre_weight_first5
    assert result["allocation_weighted"] is True
    backlog = result["backlog"]
    remaining_ids = [
        identifier for identifier in expected_order if identifier != tagged_id
    ]
    assert [story["identifier"] for story in backlog] == [tagged_id, *remaining_ids]
    for story in backlog:
        truncated = story["identifier"] not in pre_weight_first5
        assert story["analysis_truncated"] is truncated
        assert (story["analysis"] is None) is truncated
