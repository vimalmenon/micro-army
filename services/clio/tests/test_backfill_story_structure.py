import asyncio
from unittest.mock import AsyncMock, patch

import backfill_story_structure as backfill


def test_dry_run_makes_zero_put_item_calls_and_prints_before_counts(capsys, tmp_path):
    stories = [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Missing criteria",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
        },
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Has criteria and parent",
            "acceptance_criteria": "Given/When/Then",
            "parent": "MAIN-1",
        },
        {
            "app": "story",
            "id": "S-3",
            "identifier": "S-3",
            "title": "Orphan",
            "acceptance_criteria": "Done",
            "parent": None,
        },
    ]
    put_item = AsyncMock()

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(
            backfill.run_backfill(apply=False, wiki_path=tmp_path / "wiki.md")
        )

    put_item.assert_not_awaited()
    output = capsys.readouterr().out
    assert "Missing acceptance criteria: 1" in output
    assert "Unparented stories: 1" in output
    assert result["writes"] == 0
    assert result["placeholders"] == 0
    assert result["wrappers"] == 0


def _approved_signoff(tmp_path):
    path = tmp_path / "story-structure.md"
    path.write_text(
        "## Sign-off\n\n- PO: Elara — Approved 2026-12-18\n"
        "- Oracle: Approved 2026-12-18\n",
        encoding="utf-8",
    )
    return path


def test_apply_mode_adds_acceptance_criteria_placeholders(tmp_path):
    created_at = "2026-01-01T00:00:00+00:00"
    stories = [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Main story without criteria",
            "acceptance_criteria": "",
            "parent": "TOP",
            "created_at": created_at,
        }
    ]
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert result["placeholders"] == 1
    assert result["writes"] == 1
    put_item.assert_awaited_once()
    written = put_item.await_args.args[0]
    assert written["app"] == "story"
    assert written["id"] == "S-1"
    assert written["acceptance_criteria"] == backfill.PLACEHOLDER
    assert written["created_at"] == created_at
    assert written["updated_at"].endswith("+00:00")


def test_apply_mode_creates_main_story_wrappers_for_orphans(tmp_path):
    stories = [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Orphan story",
            "acceptance_criteria": "Done",
            "parent": None,
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    ]
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert result["wrappers"] == 1
    assert result["linked_orphans"] == 1
    assert result["writes"] == 2
    written_items = [call.args[0] for call in put_item.await_args_list]
    wrapper = next(item for item in written_items if item.get("main_story"))
    assert wrapper["app"] == "story"
    assert wrapper["id"] == backfill.WRAPPER_ID
    assert wrapper["acceptance_criteria"] == backfill.PLACEHOLDER
    assert wrapper["updated_at"].endswith("+00:00")
    orphan_update = next(item for item in written_items if not item.get("main_story"))
    assert orphan_update["parent"] == backfill.WRAPPER_ID
    assert orphan_update["acceptance_criteria"] == "Done"
