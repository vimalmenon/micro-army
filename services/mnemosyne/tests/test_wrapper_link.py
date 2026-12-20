import asyncio
import copy
from datetime import datetime
from unittest.mock import AsyncMock, patch

import apply


def _store(initial):
    items = {item["id"]: copy.deepcopy(item) for item in initial}
    put_calls = []

    def put_record(item):
        record = copy.deepcopy(item)
        items[record["id"]] = record
        put_calls.append(record)
        return record

    get_item = AsyncMock(side_effect=lambda app, id_: copy.deepcopy(items.get(id_)))
    put_item = AsyncMock(side_effect=put_record)
    return items, put_calls, get_item, put_item


def test_apply_links_every_orphan_to_created_wrapper_and_second_apply_run_is_noop():
    orphans = [
        {"id": "S-1", "title": "Missing parent", "acceptance_criteria": "done criteria"},
        {
            "id": "S-2",
            "title": "Empty parent",
            "acceptance_criteria": "done criteria",
            "parent": "",
        },
        {
            "id": "S-3",
            "title": "Null parent",
            "acceptance_criteria": "done criteria",
            "parent": None,
        },
    ]
    items, put_calls, get_item, put_item = _store(orphans)

    with (
        patch.object(apply, "get_item", get_item),
        patch.object(apply, "put_item", put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure(orphans))

        assert writes == put_item.await_count == 4
        wrappers = [item for item in items.values() if item.get("main_story")]
        assert [item["id"] for item in wrappers] == [apply.WRAPPER_ID]
        orphan_ids = {orphan["id"] for orphan in orphans}
        linked_ids = {
            item["id"] for item in put_calls if item.get("parent") == apply.WRAPPER_ID
        }
        assert linked_ids == orphan_ids
        assert set(items) == orphan_ids | {apply.WRAPPER_ID}
        for orphan_id in orphan_ids:
            assert items[orphan_id]["parent"] == apply.WRAPPER_ID
            assert (
                datetime.fromisoformat(items[orphan_id]["updated_at"]).tzinfo is not None
            )

        snapshot = copy.deepcopy(items)
        put_item.reset_mock()
        put_calls.clear()

        assert asyncio.run(apply.apply_story_structure(list(items.values()))) == 0
        put_item.assert_not_called()
        assert not put_calls
        assert items == snapshot


def test_apply_reuses_existing_wrapper_and_preserves_new_placeholder():
    wrapper = {"id": apply.WRAPPER_ID, "main_story": True, "title": "Existing wrapper"}
    orphan = {"id": "S-1", "title": "Missing criteria and parent"}
    items, put_calls, get_item, put_item = _store([wrapper, orphan])
    query_items = AsyncMock(return_value=[wrapper, orphan])

    with (
        patch.object(apply, "query_items", query_items),
        patch.object(apply, "get_item", get_item),
        patch.object(apply, "put_item", put_item),
    ):
        writes = asyncio.run(apply.apply_placeholders())

    assert writes == put_item.await_count == 2
    assert [item["id"] for item in put_calls] == ["S-1", "S-1"]
    assert items[apply.WRAPPER_ID] == wrapper
    assert items["S-1"]["parent"] == apply.WRAPPER_ID
    assert items["S-1"]["acceptance_criteria"] == apply.PLACEHOLDER


def test_apply_continues_linking_after_an_orphan_write_fails(caplog):
    orphans = [
        {"id": story_id, "acceptance_criteria": "done criteria"}
        for story_id in ("S-1", "S-2")
    ]
    items, put_calls, get_item, put_item = _store(orphans)
    put_record = put_item.side_effect

    def fail_first_link(item):
        if item["id"] == "S-1":
            raise RuntimeError("store unavailable")
        return put_record(item)

    put_item.side_effect = fail_first_link
    with (
        patch.object(apply, "get_item", get_item),
        patch.object(apply, "put_item", put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure(orphans))

    assert writes == 2
    assert [item["id"] for item in put_calls] == [apply.WRAPPER_ID, "S-2"]
    assert not items["S-1"].get("parent")
    assert items["S-2"]["parent"] == apply.WRAPPER_ID
    assert f"failed to link orphan S-1 to wrapper {apply.WRAPPER_ID}" in caplog.text


def test_dry_run_does_not_query_or_write(capsys):
    with (
        patch.object(apply, "query_items", AsyncMock()) as query_items,
        patch.object(apply, "put_item", AsyncMock()) as put_item,
    ):
        assert apply.main([]) == 0

    assert "DRY RUN" in capsys.readouterr().out
    query_items.assert_not_called()
    put_item.assert_not_called()
