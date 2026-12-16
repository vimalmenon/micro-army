import asyncio
from unittest.mock import AsyncMock, patch

from po import (
    _agent_attribution_map,
    _record_agent,
    backfill_agent_attribution,
    complete_story,
    get_backlog,
    pick_story,
)


def test_pick_story_records_agent():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._record_agent", new=AsyncMock()) as record_agent,
        patch("po._audit", new=AsyncMock()),
        patch("po.record_active_profile_usage", new=AsyncMock()),
    ):
        result = asyncio.run(pick_story("COM-1", agent="homelab"))

    assert result == {"identifier": "COM-1", "state": "Ready"}
    record_agent.assert_awaited_once_with("COM-1", "picked_by_agent", "homelab")


def test_complete_story_records_agent():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()),
        patch("po._record_story_dates", new=AsyncMock()),
        patch("po._record_agent", new=AsyncMock()) as record_agent,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(complete_story("COM-1", agent="macbook"))

    assert result == {"identifier": "COM-1", "state": "Done"}
    record_agent.assert_awaited_once_with("COM-1", "finished_by_agent", "macbook")


def test_pick_story_without_agent_passes_none():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._record_agent", new=AsyncMock()) as record_agent,
        patch("po._audit", new=AsyncMock()),
        patch("po.record_active_profile_usage", new=AsyncMock()),
    ):
        asyncio.run(pick_story("COM-1", agent=None))

    record_agent.assert_awaited_once_with("COM-1", "picked_by_agent", None)


def test_record_agent_writes_existing_specs_item():
    with (
        patch(
            "po.get_item",
            new=AsyncMock(
                return_value={
                    "app": "po",
                    "id": "specs:COM-1",
                    "acceptance_criteria": "AC",
                }
            ),
        ),
        patch("po.put_item", new=AsyncMock()) as put_item,
    ):
        asyncio.run(_record_agent("COM-1", "picked_by_agent", "homelab"))

    args, kwargs = put_item.call_args
    assert args == ("po", "specs:COM-1")
    assert kwargs["picked_by_agent"] == "homelab"
    assert kwargs["acceptance_criteria"] == "AC"


def test_record_agent_ignores_invalid_value():
    with (
        patch("po.get_item", new=AsyncMock()) as get_item,
        patch("po.put_item", new=AsyncMock()) as put_item,
    ):
        asyncio.run(_record_agent("COM-1", "picked_by_agent", "bogus"))

    get_item.assert_not_awaited()
    put_item.assert_not_awaited()


def test_record_agent_swallows_upstream_errors():
    with patch("po.get_item", new=AsyncMock(side_effect=RuntimeError("boom"))):
        asyncio.run(_record_agent("COM-1", "picked_by_agent", "homelab"))


def test_get_backlog_enriches_items_with_agent_attribution():
    stories = [{"identifier": "COM-1"}, {"identifier": "COM-2"}]
    with (
        patch("po._linear_get_backlog", new=AsyncMock(return_value=stories)),
        patch(
            "po._agent_attribution_map",
            new=AsyncMock(
                return_value={
                    "COM-1": {
                        "picked_by_agent": "homelab",
                        "finished_by_agent": None,
                    }
                }
            ),
        ),
    ):
        result = asyncio.run(get_backlog())

    assert result[0]["picked_by_agent"] == "homelab"
    assert "picked_by_agent" not in result[1]


def test_agent_attribution_map_reads_specs_items():
    with patch(
        "po.query_items",
        new=AsyncMock(
            return_value=[
                {"id": "specs:COM-1", "picked_by_agent": "homelab"},
                {"id": "specs:COM-2", "finished_by_agent": "macbook"},
                {"id": "other:thing", "picked_by_agent": "homelab"},
            ]
        ),
    ):
        result = asyncio.run(_agent_attribution_map())

    assert result == {
        "COM-1": {
            "picked_by_agent": "homelab",
            "finished_by_agent": None,
        },
        "COM-2": {
            "picked_by_agent": None,
            "finished_by_agent": "macbook",
        },
    }


def test_backfill_agent_attribution_tags_known_agents():
    stories = [
        {
            "identifier": "COM-1",
            "labels": ["agent:macbook"],
            "state": "Done",
        },
        {"identifier": "COM-2", "labels": [], "state": "In Progress"},
        {"identifier": "COM-3", "labels": [], "state": "Backlog"},
    ]
    with (
        patch("po._linear_get_backlog", new=AsyncMock(return_value=stories)),
        patch("po._record_agent", new=AsyncMock()) as record_agent,
    ):
        result = asyncio.run(backfill_agent_attribution())

    assert result["macbook_count"] == 1
    assert result["homelab_count"] == 1
    assert result["ambiguous_count"] == 1
    record_agent.assert_any_await("COM-1", "picked_by_agent", "macbook")
    record_agent.assert_any_await("COM-1", "finished_by_agent", "macbook")
    record_agent.assert_any_await("COM-2", "picked_by_agent", "homelab")
    assert not any(
        call.args == ("COM-2", "finished_by_agent", "homelab")
        for call in record_agent.await_args_list
    )
    assert not any(call.args[0] == "COM-3" for call in record_agent.await_args_list)
