import logging
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import disk_hygiene


def test_missing_default_tools_dir_is_a_noop(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert disk_hygiene.prune_old_tools() == 0
    assert not (tmp_path / ".hermes" / "tools").exists()


@pytest.mark.parametrize("dry_run", [False, True])
def test_prune_old_tools_preserves_protected_entries(tmp_path, caplog, dry_run):
    tools = tmp_path / "tools"
    old_dir = tools / "old-1"
    old_dir.mkdir(parents=True)
    (old_dir / "package").write_bytes(b"abc")
    old_file = tools / "archive.zip"
    old_file.write_bytes(b"defg")
    (tools / "facts.json").write_bytes(b"{}")
    (tools / "keep-1").mkdir()
    caplog.set_level(logging.INFO, logger="disk_hygiene")

    assert (
        disk_hygiene.prune_old_tools(tools, dry_run=dry_run, protected={"keep-1"}) == 7
    )

    expected = {"facts.json", "keep-1"}
    if dry_run:
        expected.update({"old-1", "archive.zip"})
        message = f"Disk hygiene old_tools dry_run candidate={tools} candidates=2"
    else:
        message = f"Disk hygiene old_tools pruned={tools}"
    assert {child.name for child in tools.iterdir()} == expected
    assert (
        "disk_hygiene",
        logging.INFO,
        f"{message} freed_bytes=7",
    ) in caplog.record_tuples


@pytest.mark.parametrize(
    ("prune", "label"),
    [
        (disk_hygiene.prune_old_tools, "old_tools"),
        (disk_hygiene.prune_apt_cache, "apt_cache"),
        (disk_hygiene.prune_backup_zips, "backup_zips"),
    ],
)
@pytest.mark.parametrize("failure", ["iteration", "deletion"])
def test_prune_warns_and_returns_zero_on_runtime_error(
    tmp_path, caplog, prune, label, failure
):
    candidate = tmp_path / "old.zip"
    candidate.write_bytes(b"data")
    target, method = (
        (Path, "iterdir") if failure == "iteration" else (disk_hygiene, "_remove_path")
    )

    with patch.object(target, method, side_effect=RuntimeError("boom")):
        assert prune(tmp_path) == 0

    assert candidate.exists()
    assert (
        "disk_hygiene",
        logging.WARNING,
        f"Disk hygiene {label} failed: boom",
    ) in caplog.record_tuples


def test_run_disk_hygiene_logs_total_freed_bytes(monkeypatch, caplog):
    for name, freed in (
        ("prune_apt_cache", 100),
        ("prune_npm_cache", 20),
        ("prune_uv_cache", 2),
        ("prune_backup_zips", 1),
    ):
        monkeypatch.setattr(disk_hygiene, name, Mock(return_value=freed))
    tools = Mock()
    monkeypatch.setattr(disk_hygiene, "prune_old_tools", tools)
    caplog.set_level(logging.INFO, logger="disk_hygiene")

    assert disk_hygiene.run_disk_hygiene() == 123
    tools.assert_not_called()
    assert (
        "disk_hygiene",
        logging.INFO,
        "Disk hygiene complete freed_bytes=123 dry_run=False",
    ) in caplog.record_tuples
