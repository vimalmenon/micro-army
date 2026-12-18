import importlib.util
import inspect
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"
)


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "backfill_before_counts_script", SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_before_counts_annotated_and_documented(mod: ModuleType) -> None:
    builder = mod.build_before_counts
    assert inspect.signature(builder).return_annotation is not inspect.Signature.empty
    assert builder.__doc__


def test_build_before_counts_classifies_main_and_orphans(mod: ModuleType) -> None:
    stories = [
        {"app": "story", "id": "M-1", "parent": "TOP"},
        {"main_story": True},
        {"app": "story", "id": "O-1", "parent": None},
        {"app": "story", "id": "O-2", "parent": ""},
        "not-a-dict",
    ]
    assert mod.build_before_counts(stories) == {"main": 2, "orphans": 2}


def test_build_before_counts_recognizes_wrapper_markers(mod: ModuleType) -> None:
    stories = [
        {"wrapper": True},
        {"id": "main-story:backfill"},
        {"id": "S-1", "identifier": "main-story:backfill"},
        {"wrapper": 1, "main_story": "true", "parent": 42},
    ]
    assert mod.build_before_counts(stories) == {"main": 3, "orphans": 1}


def test_dry_run_prints_main_and_orphan_counts_from_kv_helper(
    mod: ModuleType, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = AsyncMock(
        return_value=[
            {"app": "story", "id": "M-1", "parent": "TOP"},
            {"app": "story", "id": "O-1", "parent": None},
        ]
    )
    monkeypatch.setattr(mod, "build_story_reader", lambda *a, **k: reader)
    assert mod.main([]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == mod.DRY_RUN_BANNER
    assert "Main stories: 1" in out
    assert "Orphan stories: 1" in out
    reader.assert_awaited_once_with(None)


def test_dry_run_with_empty_reader_prints_zero_counts(
    mod: ModuleType, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = AsyncMock(return_value=[])
    monkeypatch.setattr(mod, "build_story_reader", lambda *a, **k: reader)
    assert mod.main([]) == 0
    out = capsys.readouterr().out
    assert "Main stories: 0" in out
    assert "Orphan stories: 0" in out


def test_apply_flag_does_not_print_dry_run_banner(
    mod: ModuleType, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = AsyncMock(return_value=[])
    monkeypatch.setattr(mod, "build_story_reader", lambda *a, **k: reader)
    assert mod.main(["--apply"]) == 0
    assert mod.DRY_RUN_BANNER not in capsys.readouterr().out
    reader.assert_not_awaited()
