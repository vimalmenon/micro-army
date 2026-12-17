import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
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
        patch("po._ensure_editable", new=AsyncMock(return_value={"state": "Backlog"})),
        patch("po._require_ready", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._record_agent", new=AsyncMock()) as record_agent,
        patch("po._audit", new=AsyncMock()),
        patch("po.record_active_profile_usage", new=AsyncMock()),
    ):
        result = asyncio.run(pick_story("COM-1", agent="homelab"))

    assert result == {"identifier": "COM-1", "state": "Ready"}
    record_agent.assert_awaited_once_with("COM-1", "picked_by_agent", "homelab")


def test_pick_story_does_not_touch_story_awaiting_qa():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"title": "T", "state": " in review "}),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._auto_assign_story", new=AsyncMock()) as assign,
        patch("po._record_agent", new=AsyncMock()) as record_agent,
        patch("po._audit", new=AsyncMock()) as audit,
        pytest.raises(UpstreamError, match="awaiting QA sign-off; cannot pick"),
    ):
        asyncio.run(pick_story("COM-1"))
    for action in (update_state, assign, record_agent, audit):
        action.assert_not_awaited()


def test_complete_story_records_agent():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"title": "T", "state": "In Review"}),
        ),
        patch("po.get_item_strict", new=AsyncMock(return_value={"qa_verdict": "pass"})),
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
        patch("po._ensure_editable", new=AsyncMock(return_value={"state": "Backlog"})),
        patch("po._require_ready", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._record_agent", new=AsyncMock()) as record_agent,
        patch("po._audit", new=AsyncMock()),
        patch("po.record_active_profile_usage", new=AsyncMock()),
    ):
        asyncio.run(pick_story("COM-1", agent=None))

    record_agent.assert_awaited_once_with("COM-1", "picked_by_agent", None)


@pytest.mark.parametrize(
    "agent_field, timestamp_field, timestamp",
    [
        ("picked_by_agent", "picked_at", None),
        ("finished_by_agent", "finished_at", None),
        ("finished_by_agent", "finished_at", "2026-12-16T08:00:00Z"),
    ],
)
def test_record_agent_writes_only_attribution_fields(
    agent_field, timestamp_field, timestamp
):
    with patch("po.update_item_fields", new=AsyncMock()) as update_fields:
        args = ("COM-1", agent_field, "homelab")
        asyncio.run(
            _record_agent(*args)
            if timestamp is None
            else _record_agent(*args, timestamp)
        )

    saved = update_fields.await_args.args[2][timestamp_field]
    assert datetime.fromisoformat(saved).utcoffset() == timedelta(0)
    if timestamp is not None:
        assert saved == timestamp
    update_fields.assert_awaited_once_with(
        "po",
        "specs:COM-1",
        {agent_field: "homelab", timestamp_field: saved},
    )


def test_pick_and_complete_persist_both_attribution_pairs():
    stored = {"acceptance_criteria": "AC", "qa_verdict": "pass"}

    async def update(app, item_id, fields, *, remove_fields=None):
        assert (app, item_id) == ("po", "specs:COM-1")
        stored.update(fields)

    with (
        patch(
            "po.get_item_strict", new=AsyncMock(side_effect=lambda *_: stored.copy())
        ),
        patch(
            "po.update_item_fields", new=AsyncMock(side_effect=update)
        ) as update_fields,
        patch(
            "po.get_issue",
            new=AsyncMock(
                side_effect=[
                    {"title": "T", "state": "Backlog"},
                    {"title": "T", "state": "In Review"},
                ]
            ),
        ),
        patch("po._require_ready", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
        patch("po.record_active_profile_usage", new=AsyncMock()),
    ):
        asyncio.run(pick_story("COM-1", agent="homelab"))
        assert stored["picked_by_agent"] == "homelab"
        picked_at = stored["picked_at"]
        asyncio.run(complete_story("COM-1", agent="macbook"))

    assert [call.args for call in update_state.await_args_list] == [
        ("COM-1", "Ready"),
        ("COM-1", "Done"),
    ]
    assert (
        update_fields.await_count == 3
    )  # pickup, completion dates, finish attribution
    assert stored["picked_at"] == picked_at
    assert stored["picked_by_agent"] == "homelab"
    assert stored["finished_by_agent"] == "macbook"
    assert stored["acceptance_criteria"] == "AC"
    for field in ("picked_at", "finished_at"):
        assert datetime.fromisoformat(stored[field]).utcoffset() == timedelta(0)


def test_record_agent_ignores_invalid_value():
    with patch("po.update_item_fields", new=AsyncMock()) as update_fields:
        asyncio.run(_record_agent("COM-1", "picked_by_agent", "bogus"))

    update_fields.assert_not_awaited()


def test_record_agent_swallows_upstream_errors():
    with patch(
        "po.update_item_fields", new=AsyncMock(side_effect=UpstreamError("boom"))
    ):
        asyncio.run(_record_agent("COM-1", "picked_by_agent", "homelab"))


def test_get_backlog_enriches_items_with_agent_attribution():
    stories = [{"identifier": "COM-1"}, {"identifier": "COM-2"}]
    with (
        patch("po._store_get_backlog", new=AsyncMock(return_value=stories)),
        patch(
            "po._agent_attribution_map",
            new=AsyncMock(
                return_value={
                    "COM-1": {
                        "picked_by_agent": "homelab",
                        "finished_by_agent": None,
                        "picked_at": "2026-12-16T08:00:00Z",
                        "finished_at": None,
                    }
                }
            ),
        ),
    ):
        result = asyncio.run(get_backlog())

    assert result[0]["picked_by_agent"] == "homelab"
    assert result[0]["picked_at"] == "2026-12-16T08:00:00Z"
    assert result[0]["finished_at"] is None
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
            "picked_at": None,
            "finished_at": None,
        },
        "COM-2": {
            "picked_by_agent": None,
            "finished_by_agent": "macbook",
            "picked_at": None,
            "finished_at": None,
        },
    }


def test_backfill_agent_attribution_tags_known_agents():
    stories = [
        {
            "identifier": "COM-1",
            "labels": ["agent:macbook"],
            "state": "Done",
        },
        {"identifier": "COM-2", "labels": [], "state": "In Review"},
        {"identifier": "COM-3", "labels": [], "state": "Backlog"},
    ]
    with (
        patch("po._store_get_backlog", new=AsyncMock(return_value=stories)),
        patch("po._record_agent", new=AsyncMock()) as record_agent,
        patch(
            "po.backfill_agent_timestamps",
            new=AsyncMock(return_value={"timestamps_filled": 2}),
        ) as backfill,
    ):
        result = asyncio.run(backfill_agent_attribution())

    assert result["macbook_count"] == 1
    assert result["homelab_count"] == 1
    assert result["ambiguous_count"] == 1
    backfill.assert_awaited_once_with()
    assert result["timestamps"] == {"timestamps_filled": 2}
    assert result["timestamps_filled"] == 2
    record_agent.assert_any_await("COM-1", "picked_by_agent", "macbook")
    record_agent.assert_any_await("COM-1", "finished_by_agent", "macbook")
    record_agent.assert_any_await("COM-2", "picked_by_agent", "homelab")
    assert not any(
        call.args == ("COM-2", "finished_by_agent", "homelab")
        for call in record_agent.await_args_list
    )
    assert not any(call.args[0] == "COM-3" for call in record_agent.await_args_list)
