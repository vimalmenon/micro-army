import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_acceptance_criteria.py"
)


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_backfill_acceptance_criteria", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_script()


def _stories():
    return [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Main missing",
            "acceptance_criteria": "",
            "parent": None,
        },
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Main has criteria",
            "acceptance_criteria": "## Acceptance Criteria\n- Works",
            "parent": None,
        },
        {
            "app": "story",
            "id": "S-3",
            "identifier": "S-3",
            "title": "Child",
            "acceptance_criteria": "",
            "parent": "S-1",
        },
    ]


def test_parser_defaults_to_dry_run_and_apply_flag_enables_writes():
    assert backfill.build_parser().parse_args([]).apply is False
    assert backfill.build_parser().parse_args(["--apply"]).apply is True


def test_dry_run_without_apply_flag_makes_no_writes(capsys):
    query = AsyncMock(return_value=_stories())
    apply_story_structure = AsyncMock(return_value=1)
    with (
        patch.object(backfill.apply, "query_items", new=query),
        patch.object(
            backfill.apply, "apply_story_structure", new=apply_story_structure
        ),
    ):
        exit_code = backfill.main([])

    assert exit_code == 0
    query.assert_awaited_once_with()
    apply_story_structure.assert_not_awaited()
    output = capsys.readouterr().out
    assert "Main stories missing acceptance criteria: 1" in output
    assert "Dry run — no changes written" in output


def test_apply_flag_triggers_write_path(capsys):
    query = AsyncMock(return_value=_stories())
    apply_story_structure = AsyncMock(return_value=2)
    with (
        patch.object(backfill.apply, "query_items", new=query),
        patch.object(
            backfill.apply, "apply_story_structure", new=apply_story_structure
        ),
    ):
        exit_code = backfill.main(["--apply"])

    assert exit_code == 0
    apply_story_structure.assert_awaited_once_with(_stories())
    output = capsys.readouterr().out
    assert "Main stories missing acceptance criteria: 1" in output
    assert "Wrote 2 item(s)" in output
    assert "Dry run — no changes written" not in output


def test_run_backfill_toggles_writes_on_apply_flag(capsys):
    apply_story_structure = AsyncMock(return_value=1)
    with patch.object(
        backfill.apply, "apply_story_structure", new=apply_story_structure
    ):
        dry = asyncio.run(backfill.run_backfill(apply_writes=False, stories=_stories()))
        assert dry == {"missing": 1, "writes": 0}
        apply_story_structure.assert_not_awaited()

        applied = asyncio.run(
            backfill.run_backfill(apply_writes=True, stories=_stories())
        )
        assert applied == {"missing": 1, "writes": 1}
        apply_story_structure.assert_awaited_once_with(_stories())
