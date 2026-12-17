import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from po import (
    UNKNOWN_ATTRIBUTION_TIMESTAMP,
    backfill_agent_attribution,
    backfill_agent_timestamps,
    build_attribution_fields,
    build_state_attribution_fields,
    get_story_specs,
    list_story_specs,
    record_state_attribution,
    set_story_specs,
)

PICKED = "2026-12-16T08:00:00+00:00"
FINISHED = "2026-12-16T09:00:00+00:00"


@pytest.mark.parametrize(
    "field, agent, expected",
    [
        (
            "picked_by_agent",
            "homelab",
            {"picked_by_agent": "homelab", "picked_at": PICKED},
        ),
        (
            "finished_by_agent",
            "other",
            {"finished_by_agent": "other", "finished_at": PICKED},
        ),
        ("picked_at", "macbook", {}),
        ("picked_by_agent", "unknown", {}),
        ("finished_by_agent", None, {}),
    ],
)
def test_build_attribution_fields(field, agent, expected):
    assert build_attribution_fields(field, agent, PICKED) == expected


@pytest.mark.parametrize(
    "state, agent, field",
    [
        ("In Progress", "macbook", "picked_by_agent"),
        (" in progress ", "other", "picked_by_agent"),
        ("Done", "homelab", "finished_by_agent"),
        ("canceled", "macbook", "finished_by_agent"),
        ("Archived", "other", "finished_by_agent"),
        ("Ready", "homelab", None),
        ("Todo", "homelab", None),
        ("Blocked", "homelab", None),
        ("Duplicate", "homelab", None),
        ("Done", "unknown", None),
    ],
)
def test_state_builder_agrees_with_po_builder(state, agent, field):
    expected = build_attribution_fields(field, agent, PICKED) if field else {}
    assert build_state_attribution_fields(state, agent, PICKED) == expected


@pytest.mark.parametrize(
    "state, normalized, agent, agent_field, time_field",
    [
        ("in progress", "In Progress", "macbook", "picked_by_agent", "picked_at"),
        ("Done", "Done", "homelab", "finished_by_agent", "finished_at"),
    ],
)
def test_record_state_attribution(state, normalized, agent, agent_field, time_field):
    with (
        patch("po.get_item_strict", new=AsyncMock()) as get,
        patch("po.update_item_fields", new=AsyncMock()) as put,
    ):
        result = asyncio.run(record_state_attribution("COM-1", state, agent))

    timestamp = result["fields"][time_field]
    assert datetime.fromisoformat(timestamp).utcoffset() == timedelta(0)
    fields = {agent_field: agent, time_field: timestamp}
    assert result == {"identifier": "COM-1", "state": normalized, "fields": fields}
    get.assert_not_awaited()
    put.assert_awaited_once_with("po", "specs:COM-1", fields)


def test_record_state_attribution_skips_unrelated_state():
    with (patch("po.update_item_fields", new=AsyncMock()) as put,):
        result = asyncio.run(record_state_attribution("COM-1", "Ready", "homelab"))

    assert result == {"identifier": "COM-1", "state": "Ready", "fields": {}}
    put.assert_not_awaited()


def test_record_state_attribution_write_failure_is_fail_soft(caplog):
    with (
        patch(
            "po.update_item_fields",
            new=AsyncMock(side_effect=UpstreamError("Clio unavailable")),
        ),
    ):
        result = asyncio.run(
            record_state_attribution("COM-1", "Done", "other", FINISHED)
        )

    assert result["fields"] == {"finished_by_agent": "other", "finished_at": FINISHED}
    assert (
        "failed to record finished_by_agent, finished_at for COM-1: Clio unavailable"
        in caplog.text
    )


def test_backfill_agent_timestamps_is_idempotent(caplog):
    rows = [
        {
            "app": "po",
            "id": "specs:COM-1",
            "picked_by_agent": "homelab",
            "updated_at": PICKED,
            "updatedAt": FINISHED,
            "test_notes": "TN",
        },
        {"id": "specs:COM-2", "finished_by_agent": "macbook", "completed_at": FINISHED},
        {"id": "specs:COM-3", "picked_by_agent": "homelab", "picked_at": PICKED},
        {"id": "specs:COM-4"},
        {"id": "specs:COM-5", "picked_by_agent": "macbook"},
        {"id": "other:COM-6", "picked_by_agent": "homelab"},
        {
            "id": "specs:COM-7",
            "picked_by_agent": "other",
            "finished_by_agent": "other",
            "picked_at": None,
            "finished_at": "",
            "updated_at": 123,
            "updatedAt": "",
            "started_at": PICKED,
            "completed_at": FINISHED,
        },
        {"id": "specs:COM-8", "picked_by_agent": "other", "updatedAt": PICKED},
    ]
    stored = {row["id"]: row for row in rows}

    async def save(app, item_id, payload):
        assert app == "po"
        assert not {"app", "id"}.intersection(payload)
        stored[item_id] = {**stored[item_id], **payload}

    with (
        patch(
            "po.query_items",
            new=AsyncMock(side_effect=lambda *_, **__: list(stored.values())),
        ) as query,
        patch("po.update_item_fields", new=AsyncMock(side_effect=save)) as put,
    ):
        result = asyncio.run(backfill_agent_timestamps())
        query.assert_awaited_once_with("po", id_prefix="specs:")
        assert [call.args[1] for call in put.await_args_list] == [
            "specs:COM-1",
            "specs:COM-2",
            "specs:COM-5",
            "specs:COM-7",
            "specs:COM-8",
        ]
        put.reset_mock()
        rerun = asyncio.run(backfill_agent_timestamps())
        put.assert_not_awaited()

    assert result == {
        "updated": 5,
        "timestamps_filled": 6,
        "skipped_existing": 1,
        "skipped_no_agent": 1,
        "sentinel_count": 1,
        "errors": 0,
    }
    assert rerun == {
        "updated": 0,
        "timestamps_filled": 0,
        "skipped_existing": 7,
        "skipped_no_agent": 1,
        "sentinel_count": 0,
        "errors": 0,
    }
    assert stored["specs:COM-1"] == {**rows[0], "picked_at": PICKED}
    assert stored["specs:COM-2"]["finished_at"] == FINISHED
    assert stored["specs:COM-5"]["picked_at"] == UNKNOWN_ATTRIBUTION_TIMESTAMP
    assert stored["specs:COM-7"]["picked_at"] == PICKED
    assert stored["specs:COM-7"]["finished_at"] == FINISHED
    assert stored["specs:COM-8"]["picked_at"] == PICKED
    assert (
        f"specs:COM-5 picked_by_agent using sentinel {UNKNOWN_ATTRIBUTION_TIMESTAMP}"
        in caplog.text
    )


def test_backfill_continues_after_write_failure(caplog):
    rows = [
        {"id": f"specs:COM-{n}", "picked_by_agent": "homelab", "updated_at": PICKED}
        for n in (1, 2)
    ]
    with (
        patch("po.query_items", new=AsyncMock(return_value=rows)),
        patch(
            "po.update_item_fields",
            new=AsyncMock(side_effect=[UpstreamError("failed"), None]),
        ) as put,
    ):
        result = asyncio.run(backfill_agent_timestamps())

    assert result["errors"] == result["updated"] == result["timestamps_filled"] == 1
    assert put.await_args.args == ("po", "specs:COM-2", {"picked_at": PICKED})
    assert "failed to backfill timestamps for specs:COM-1: failed" in caplog.text


def test_agent_backfill_reports_timestamp_summary_failure(caplog):
    with (
        patch("po._store_get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "po.backfill_agent_timestamps",
            new=AsyncMock(side_effect=UpstreamError("failed")),
        ),
    ):
        result = asyncio.run(backfill_agent_attribution())

    assert result["timestamps"] == {}
    assert result["timestamps_filled"] == 0
    assert "agent timestamp backfill failed" in caplog.text


def test_specs_read_and_save_preserve_attribution():
    metadata = {
        "picked_by_agent": "homelab",
        "finished_by_agent": "macbook",
        "picked_at": PICKED,
        "finished_at": FINISHED,
        "started_at": PICKED,
        "completed_at": FINISHED,
    }
    item = {"id": "specs:COM-1", **metadata}
    with (
        patch("po.get_item_strict", new=AsyncMock(return_value=item)),
        patch("po.query_items", new=AsyncMock(return_value=[item])),
        patch(
            "po.update_item_fields",
            new=AsyncMock(
                side_effect=lambda app, key, fields, **kw: {**item, **fields}
            ),
        ) as put,
    ):
        saved = asyncio.run(
            set_story_specs("COM-1", acceptance_criteria="new criteria")
        )
        got = asyncio.run(get_story_specs("COM-1"))
        (listed,) = asyncio.run(list_story_specs())

    for result in (saved, got, listed):
        assert {field: result[field] for field in metadata} == metadata
    fields = put.await_args.args[2]
    assert metadata.keys().isdisjoint(fields)
    assert (
        saved["acceptance_criteria"] == fields["acceptance_criteria"] == "new criteria"
    )


def test_specs_routes_expose_stored_attribution(client, admin_headers):
    fields = {
        "picked_by_agent": "homelab",
        "finished_by_agent": "macbook",
        "picked_at": PICKED,
        "finished_at": FINISHED,
    }
    item = {"id": "specs:COM-1", **fields}
    path = "/po/story/COM-1/specs"
    with (
        patch("po.get_item_strict", new=AsyncMock(return_value=item)),
        patch("po.query_items", new=AsyncMock(return_value=[item])),
        patch(
            "po.update_item_fields",
            new=AsyncMock(
                side_effect=lambda app, key, fields, **kw: {**item, **fields}
            ),
        ),
    ):
        fetched = client.get(path, headers=admin_headers)
        saved = client.post(path, headers=admin_headers, json={})
        listed = client.get("/po/specs", headers=admin_headers)

    assert fetched.status_code == saved.status_code == listed.status_code == 200
    for spec in (fetched.json(), saved.json(), listed.json()[0]):
        assert {field: spec[field] for field in fields} == fields
