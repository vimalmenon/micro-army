import inspect
from unittest.mock import AsyncMock

import apply


def test_apply_cli_prints_write_counter_from_apply_routine(capsys, monkeypatch):
    mock = AsyncMock(return_value=3)
    monkeypatch.setattr(apply, "apply_story_structure", mock)

    assert apply.main(["--apply"]) == 0
    out = capsys.readouterr().out
    assert "3" in out and "writes" in out
    mock.assert_awaited_once_with()


def test_second_apply_run_reports_zero_writes(capsys, monkeypatch):
    mock = AsyncMock(side_effect=[2, 0])
    monkeypatch.setattr(apply, "apply_story_structure", mock)

    first = apply.main(["--apply"])
    out1 = capsys.readouterr().out
    second = apply.main(["--apply"])
    out2 = capsys.readouterr().out

    assert first == second == 0
    assert "2" in out1
    assert "Apply summary: 0 writes" in out2
    assert mock.await_count == 2


def test_dry_run_without_apply_prints_banner_and_skips_apply(capsys, monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(apply, "apply_story_structure", mock)

    assert apply.main([]) == 0
    assert "DRY RUN — no changes written" in capsys.readouterr().out
    mock.assert_not_awaited()


def test_main_annotated_and_documented():
    assert inspect.signature(apply.main).return_annotation is int
    assert apply.main.__doc__
