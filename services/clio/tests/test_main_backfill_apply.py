import asyncio
import json
import logging
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import main


def test_dry_run_makes_zero_update_item_calls(monkeypatch, capsys):
    stories = [{"app": "story", "id": "S-1", "acceptance_criteria": ""}]
    update = MagicMock()
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.apply_backfill_updates(apply=False, stories=stories)) == 0
    update.assert_not_called()

    monkeypatch.setattr(main.dynamo, "query", MagicMock(return_value=stories))

    assert main.main([]) == 0
    assert "DRY RUN" in capsys.readouterr().out
    update.assert_not_called()


def test_apply_writes_filtered_records_with_acceptance_criteria_and_iso_updated_at(
    monkeypatch,
):
    stories = [
        {"app": "story", "id": "S-1", "acceptance_criteria": ""},
        {"app": "story", "id": "S-2", "acceptance_criteria": "   "},
        {"app": "story", "id": "S-3", "acceptance_criteria": None},
        {"app": "story", "id": "S-4"},
        {"app": "story", "id": "S-5", "acceptance_criteria": "Existing criteria"},
    ]
    update = AsyncMock(return_value={"Attributes": {"ok": True}})
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.apply_backfill_updates(apply=True, stories=stories)) == 4
    assert update.await_count == 4
    assert [call.kwargs["key"] for call in update.await_args_list] == [
        {"app": "story", "id": sid} for sid in ("S-1", "S-2", "S-3", "S-4")
    ]
    for call in update.await_args_list:
        assert call.args[0] == main.settings.dynamo_table_name
        assert call.kwargs["update_expression"] == (
            "SET acceptance_criteria = :criteria, updated_at = :updated_at"
        )
        values = call.kwargs["expression_attr_values"]
        assert values[":criteria"] == "Acceptance criteria to be defined."
        assert datetime.fromisoformat(values[":updated_at"]).utcoffset() == timedelta(0)


def test_main_apply_prints_applied_changes_and_writes(monkeypatch, capsys):
    stories = [
        {"app": "story", "id": "S-1", "acceptance_criteria": None},
        {"app": "story", "id": "S-2", "acceptance_criteria": "Done"},
    ]
    monkeypatch.setattr(main.dynamo, "query", MagicMock(return_value=stories))
    update = MagicMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert main.main(["--apply"]) == 0
    assert "Applied 1 changes" in capsys.readouterr().out
    update.assert_called_once()
    assert update.call_args.kwargs["key"] == {"app": "story", "id": "S-1"}
    values = update.call_args.kwargs["expression_attr_values"]
    assert datetime.fromisoformat(values[":updated_at"]).utcoffset() == timedelta(0)


def test_apply_fail_soft_on_update_error_logs_and_continues(monkeypatch, caplog):
    stories = [{"id": "S-1"}, {"identifier": "S-2"}, {}]
    update = AsyncMock(side_effect=[RuntimeError("boom"), {"Attributes": {}}])
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.apply_backfill_updates(apply=True, stories=stories)) == 1
    assert update.await_count == 2
    assert update.await_args.kwargs["key"] == {"app": "story", "id": "S-2"}
    assert (
        main.__name__,
        logging.ERROR,
        "Failed backfill update for S-1: boom",
    ) in caplog.record_tuples


def test_build_backfill_updates_filters_missing_none_blank_and_queries_story_partition(
    monkeypatch,
):
    stories = json.loads(
        """
        [
            {"id": "missing"},
            {"id": "null", "acceptance_criteria": null},
            {"id": "blank", "acceptance_criteria": "   "},
            {"id": "wrong-type", "acceptance_criteria": 42},
            {"id": "empty-list", "acceptance_criteria": []},
            {"id": "blank-list", "acceptance_criteria": ["", " "]},
            {"id": "valid-list", "acceptance_criteria": ["", "Done"]},
            "not-a-dict"
        ]
        """
    )
    stories.extend(
        [
            {"id": "empty-tuple", "acceptance_criteria": ()},
            {"id": "blank-tuple", "acceptance_criteria": ("", "\t")},
            {"id": "valid-tuple", "acceptance_criteria": ("Done",)},
        ]
    )
    query = MagicMock(return_value=stories)
    monkeypatch.setattr(main.dynamo, "query", query)

    expected = [
        "missing",
        "null",
        "blank",
        "wrong-type",
        "empty-list",
        "blank-list",
        "empty-tuple",
        "blank-tuple",
    ]
    assert [story["id"] for story in main.build_backfill_updates(stories)] == expected
    assert main.build_backfill_updates([]) == []
    query.assert_not_called()

    assert [story["id"] for story in main.build_backfill_updates()] == expected
    query.assert_called_once_with(
        main.settings.dynamo_table_name,
        key_condition_expression="app = :app",
        expression_attr_values={":app": main.STORY_PARTITION},
    )
