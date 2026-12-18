import importlib.util
import inspect
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"
)


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    """Load the standalone script without importing the source implementation."""
    spec = importlib.util.spec_from_file_location("backfill_cli_script", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_main_has_int_return_annotation_and_docstring(mod: ModuleType) -> None:
    assert inspect.signature(mod.main).return_annotation is int
    assert mod.main.__doc__ and mod.main.__doc__.strip()
    assert mod.build_parser.__doc__
    assert (
        inspect.signature(mod.build_parser).return_annotation
        is not inspect.Signature.empty
    )


def test_parser_apply_flag_defaults_false_and_can_be_enabled(mod: ModuleType) -> None:
    parser = mod.build_parser()
    assert parser.parse_args([]).apply is False
    assert parser.parse_args(["--apply"]).apply is True


def test_main_no_args_returns_zero_and_prints_dry_run(
    mod: ModuleType, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    reader = AsyncMock(return_value=[])
    monkeypatch.setattr(mod, "build_story_reader", lambda: reader)
    assert mod.main([]) == 0
    out = capsys.readouterr().out
    assert mod.DRY_RUN_BANNER in out
    assert "DRY RUN" in out


def test_main_apply_flag_returns_zero_for_skeleton(
    mod: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    assert mod.main(["--apply"]) == 0
    assert mod.DRY_RUN_BANNER not in capsys.readouterr().out


def test_script_runs_as_subprocess_with_no_args_exits_zero() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH)], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stderr
    assert "DRY RUN" in result.stdout
    assert "Main stories:" in result.stdout
    assert "Orphan stories:" in result.stdout
