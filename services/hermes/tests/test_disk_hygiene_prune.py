import logging

from disk_hygiene import (
    prune_apt_cache,
    prune_backup_zips,
    prune_npm_cache,
    prune_uv_cache,
    run_disk_hygiene,
)


def _write(path, size=10):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_missing_paths_are_noops_for_all_prune_helpers(tmp_path):
    missing = tmp_path / "does-not-exist"
    assert prune_apt_cache(missing) == 0
    assert prune_npm_cache(missing) == 0
    assert prune_uv_cache(missing) == 0
    assert prune_backup_zips(missing) == 0
    assert not missing.exists()


def test_prune_apt_cache_deletes_contents_logs_info_and_is_idempotent(tmp_path, caplog):
    cache = tmp_path / "apt"
    _write(cache / "a.deb", 12)
    _write(cache / "partial" / "b.deb", 8)

    with caplog.at_level(logging.INFO, logger="disk_hygiene"):
        freed = prune_apt_cache(cache)

    assert freed == 20
    assert list(cache.iterdir()) == []
    assert "freed_bytes=20" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="disk_hygiene"):
        assert prune_apt_cache(cache) == 0
    assert cache.exists()


def test_prune_npm_and_uv_caches_delete_files_and_log(tmp_path, caplog):
    npm = tmp_path / "npm" / "_cacache"
    _write(npm / "blob", 30)
    uv = tmp_path / "uv"
    _write(uv / "wheel", 15)

    with caplog.at_level(logging.INFO, logger="disk_hygiene"):
        assert prune_npm_cache(tmp_path / "npm") == 30
        assert prune_uv_cache(uv) == 15

    assert not (npm / "blob").exists()
    assert not (uv / "wheel").exists()
    assert "freed_bytes=30" in caplog.text
    assert "freed_bytes=15" in caplog.text


def test_dry_run_reports_candidates_without_deleting(tmp_path, caplog):
    cache = tmp_path / "apt"
    _write(cache / "a.deb", 20)
    zips = tmp_path / "backups"
    _write(zips / "pre-update-1.zip", 40)
    _write(zips / "keep.txt", 5)

    with caplog.at_level(logging.INFO, logger="disk_hygiene"):
        assert prune_apt_cache(cache, dry_run=True) == 20
        assert prune_backup_zips(zips, dry_run=True) == 40

    assert (cache / "a.deb").exists()
    assert (zips / "pre-update-1.zip").exists()
    assert "dry_run" in caplog.text
    assert "freed_bytes=20" in caplog.text
    assert "freed_bytes=40" in caplog.text


def test_prune_backup_zips_only_removes_zips_and_rerun_is_noop(tmp_path):
    backups = tmp_path / "backups"
    _write(backups / "pre-update-1.zip", 10)
    _write(backups / "old.zip", 20)
    _write(backups / "keep.txt", 7)

    assert prune_backup_zips(backups) == 30
    assert not (backups / "pre-update-1.zip").exists()
    assert not (backups / "old.zip").exists()
    assert (backups / "keep.txt").exists()
    assert prune_backup_zips(backups) == 0


def test_run_disk_hygiene_uses_helpers(monkeypatch):
    calls = []

    def helper(name, value):
        def run(dry_run=False):
            calls.append((name, dry_run))
            return value

        return run

    monkeypatch.setattr("disk_hygiene.prune_apt_cache", helper("apt", 1))
    monkeypatch.setattr("disk_hygiene.prune_npm_cache", helper("npm", 2))
    monkeypatch.setattr("disk_hygiene.prune_uv_cache", helper("uv", 3))
    monkeypatch.setattr("disk_hygiene.prune_backup_zips", helper("zips", 4))

    assert run_disk_hygiene(dry_run=True) == 10
    assert calls == [("apt", True), ("npm", True), ("uv", True), ("zips", True)]
