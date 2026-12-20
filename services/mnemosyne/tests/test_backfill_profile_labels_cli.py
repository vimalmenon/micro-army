"""Tests for the profile-label backfill CLI flags and pure classifier."""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_profile_labels.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_backfill_profile_labels_cli", SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_script()


def test_module_exposes_main_guard_and_imports_cleanly():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "def main(" in source
    assert 'if __name__ == "__main__":' in source
    assert callable(backfill.main)
    assert source.index('if __name__ == "__main__":') > source.index("def main(")


def test_parser_defaults_to_dry_run_mode():
    args = backfill.build_parser().parse_args([])
    assert args.dry_run is True
    assert args.apply is False


def test_parser_accepts_explicit_dry_run_and_apply_flags():
    dry = backfill.build_parser().parse_args(["--dry-run"])
    assert dry.dry_run is True
    assert dry.apply is False

    applied = backfill.build_parser().parse_args(["--apply"])
    assert applied.dry_run is False
    assert applied.apply is True


def test_parser_rejects_both_dry_run_and_apply_together():
    parser = backfill.build_parser()
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["--dry-run", "--apply"])
    assert exc_info.value.code == 2


def test_no_flags_runs_dry_run_without_writes():
    run_backfill = AsyncMock(return_value={"total": 0, "missing": 0, "writes": 0})
    with patch.object(backfill, "run_backfill", new=run_backfill):
        assert backfill.main([]) == 0
    run_backfill.assert_awaited_once_with(apply_writes=False, profile="admin")


def test_apply_flag_enables_writes():
    run_backfill = AsyncMock(return_value={"total": 1, "missing": 1, "writes": 1})
    with patch.object(backfill, "run_backfill", new=run_backfill):
        assert backfill.main(["--apply"]) == 0
    run_backfill.assert_awaited_once_with(apply_writes=True, profile="admin")


def test_classify_issue_skips_when_any_label_starts_with_profile_prefix():
    cases = [
        ["profile:admin"],
        ["Backend", "profile:vimalmenon"],
        ["profile:completeautomate", "P2"],
        ["profile:"],
        ("agent:mac4", "profile:admin"),
    ]
    for labels in cases:
        assert backfill.classify_issue({"labels": labels}) == "skip", labels


def test_classify_issue_updates_when_no_label_starts_with_profile_prefix():
    cases = [
        [],
        ["Backend"],
        ["not-profile:admin"],
        ["agent:mac4", "P2"],
        None,
    ]
    for labels in cases:
        assert backfill.classify_issue({"labels": labels}) == "update", labels
    assert backfill.classify_issue({}) == "update"
    assert backfill.classify_issue({"labels": ["profile-less"]}) == "update"
    assert backfill.classify_issue({"labels": "profile:admin"}) == "update"
    assert backfill.classify_issue({"labels": [123, "profile:admin"]}) == "skip"


def test_classify_issue_is_pure_documented_and_annotated():
    issue = {"identifier": "COM-1", "labels": ["Backend"]}
    snapshot = {"identifier": "COM-1", "labels": ["Backend"]}
    assert backfill.classify_issue(issue) == "update"
    assert issue == snapshot
    assert backfill.classify_issue.__doc__
    sig = inspect.signature(backfill.classify_issue)
    assert sig.return_annotation in (str, "str")
    assert "issue" in sig.parameters
