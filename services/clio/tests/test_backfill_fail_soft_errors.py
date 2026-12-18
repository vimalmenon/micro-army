import asyncio
import logging
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import backfill_story_structure as backfill
import pytest


def approved_signoff(tmp_path: Path) -> Path:
    path = tmp_path / "story-structure.md"
    path.write_text(
        "## Sign-off\n\n- PO: Approved\n- Oracle: Approved\n", encoding="utf-8"
    )
    return path


def _apply(stories, put_item, caplog, tmp_path):
    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
    ):
        return asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )


@pytest.mark.parametrize(
    ("broken_fields", "error"),
    [
        ({"parent": "TOP"}, "<unknown>: story is missing an id or identifier"),
        ({"id": "S-1", "updated_at": "invalid"}, "S-1: updated_at must be a valid ISO"),
    ],
)
def test_failing_record_logs_error_continues_and_makes_no_put_item_call(
    caplog, tmp_path, broken_fields, error
):
    stories = [
        {
            "app": "story",
            "title": "Broken record",
            "acceptance_criteria": "",
            **broken_fields,
        },
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Good record",
            "acceptance_criteria": "",
            "parent": "TOP",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    ]
    put_item = AsyncMock(return_value={"ok": True})

    result = _apply(stories, put_item, caplog, tmp_path)

    assert result["failures"] == result["placeholders"] == result["writes"] == 1
    put_item.assert_awaited_once()
    written = put_item.await_args.args[0]
    assert written["id"] == "S-2"
    assert written["acceptance_criteria"] == backfill.PLACEHOLDER
    assert datetime.fromisoformat(written["updated_at"]).utcoffset() is not None
    (record,) = caplog.records
    assert record.name == backfill.__name__
    assert record.levelno == logging.ERROR
    assert f"failed to build backfill record for {error}" in record.getMessage()


def test_put_item_failure_logs_error_and_remaining_record_processed(caplog, tmp_path):
    stories = [
        {"id": story_id, "acceptance_criteria": "", "parent": "TOP"}
        for story_id in ("S-1", "S-2")
    ]
    put_item = AsyncMock(side_effect=[RuntimeError("clio put failed"), {"ok": True}])

    result = _apply(stories, put_item, caplog, tmp_path)

    assert result["failures"] == result["placeholders"] == result["writes"] == 1
    assert put_item.await_count == 2
    assert [call.args[0]["id"] for call in put_item.await_args_list] == ["S-1", "S-2"]
    assert caplog.record_tuples == [
        (
            backfill.__name__,
            logging.ERROR,
            "failed to add acceptance criteria placeholder to S-1: clio put failed",
        )
    ]


def test_nonzero_exit_only_on_total_clio_failure_raises_system_exit(
    caplog, monkeypatch, capsys
):
    fetch = AsyncMock(side_effect=RuntimeError("clio scan returned 503"))
    put_item = AsyncMock()
    monkeypatch.setattr(backfill, "fetch_stories", fetch)
    monkeypatch.setattr(backfill, "put_item", put_item)
    with (
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
        pytest.raises(SystemExit) as exc,
    ):
        backfill.main([])

    assert exc.value.code == 1
    put_item.assert_not_awaited()
    assert caplog.messages == [
        "failed to fetch stories from Clio: clio scan returned 503",
        "backfill run failed: clio scan returned 503",
    ]
    assert capsys.readouterr().err == "Error: clio scan returned 503\n"


def test_main_returns_zero_when_per_record_failures_occur(monkeypatch):
    run = AsyncMock(
        return_value={
            "failures": 1,
            "writes": 1,
            "placeholders": 1,
            "wrappers": 0,
            "linked_orphans": 0,
            "missing_criteria": 2,
            "orphans": 0,
        }
    )
    monkeypatch.setattr(backfill, "run_backfill", run)

    assert backfill.main([]) == 0
    run.assert_awaited_once_with(apply=False)


def test_build_backfill_record_validates_and_builds_iso_fields():
    story = {"identifier": "S-1", "labels": ["backfill"]}
    item = backfill.build_backfill_record(story)

    assert item["app"] == backfill.STORY_APP
    assert item["id"] == "S-1"
    assert item["created_at"] == item["updated_at"]
    assert datetime.fromisoformat(item["created_at"]).utcoffset() is not None
    assert item["labels"] == story["labels"]
    assert item["labels"] is not story["labels"]
    assert story == {"identifier": "S-1", "labels": ["backfill"]}
    with pytest.raises(ValueError, match="missing an id or identifier"):
        backfill.build_backfill_record({})
    with pytest.raises(ValueError, match="created_at must be a valid ISO"):
        backfill.build_backfill_record({"id": "S-1", "created_at": "invalid"})
    with pytest.raises(ValueError, match="app must be a non-empty string"):
        backfill.build_backfill_record({"id": "S-1", "app": ""})
    with pytest.raises(ValueError, match="id must be a non-empty string"):
        backfill.build_backfill_record({"id": 123})
    with pytest.raises(ValueError, match="story must be a dict"):
        backfill.build_backfill_record([])
