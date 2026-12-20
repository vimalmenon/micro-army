import json
from functools import partial

import pytest

import disk_hygiene
from disk_hygiene import (
    load_protected_active_versions,
    prune_apt_cache,
    prune_backup_zips,
    prune_npm_cache,
    prune_uv_cache,
    run_disk_hygiene,
)


def write_file(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_facts_protects_active_entries(tmp_path):
    facts = tmp_path / "facts.json"
    facts.write_text(
        json.dumps(
            {
                "packages": {
                    "node": {"entry": "node-22", "active": "22"},
                    "python": {"entry": "python-3.12"},
                    "empty": {"entry": ""},
                    "bad": "not-a-dict",
                }
            }
        ),
        encoding="utf-8-sig",
    )

    assert load_protected_active_versions(facts) == {"node-22", "python-3.12"}


def test_missing_and_malformed_facts_fail_soft(tmp_path):
    facts = tmp_path / "facts.json"

    assert load_protected_active_versions(facts) == set()
    write_file(facts, b'{"packages":')
    assert load_protected_active_versions(facts) == set()


def test_apt_prune_can_rerun_after_cache_refills(tmp_path):
    cache = tmp_path / "apt"
    write_file(cache / "a.deb", b"abc")
    write_file(cache / "partial" / "b.deb", b"defg")

    assert prune_apt_cache(cache) == 7
    assert list(cache.iterdir()) == []
    assert prune_apt_cache(cache) == 0

    (cache / "new.deb").write_bytes(b"hi")
    assert prune_apt_cache(cache) == 2
    assert list(cache.iterdir()) == []


@pytest.mark.parametrize(
    ("prune", "directory", "filename"),
    [
        (prune_apt_cache, "apt", "partial/package.deb"),
        (prune_npm_cache, ".npm", "_cacache/blob"),
        (prune_uv_cache, "uv", "wheels/archive"),
    ],
)
def test_cache_dry_run_matches_real_prune(tmp_path, prune, directory, filename):
    cache = tmp_path / directory
    candidate = write_file(cache / filename, b"cached data")

    assert prune(cache, dry_run=True) == 11
    assert candidate.read_bytes() == b"cached data"
    assert prune(cache) == 11
    assert not candidate.exists()


def test_backup_dry_run_and_rerun_keep_non_zips(tmp_path):
    backups = tmp_path / "backups"
    first = write_file(backups / "first.zip", b"abc")
    second = write_file(backups / "second.zip", b"defg")
    keep = write_file(backups / "keep.txt", b"keep")

    assert prune_backup_zips(backups, dry_run=True) == 7
    assert first.read_bytes() == b"abc"
    assert second.read_bytes() == b"defg"
    assert keep.read_bytes() == b"keep"

    assert prune_backup_zips(backups) == 7
    assert prune_backup_zips(backups) == 0
    assert list(backups.iterdir()) == [keep]
    assert keep.read_bytes() == b"keep"


def test_disk_hygiene_rerun_on_cleared_dirs(tmp_path, monkeypatch):
    for prune in (prune_apt_cache, prune_npm_cache, prune_uv_cache, prune_backup_zips):
        directory = tmp_path / prune.__name__
        write_file(directory / "candidate.zip", b"data")
        monkeypatch.setattr(disk_hygiene, prune.__name__, partial(prune, directory))

    assert run_disk_hygiene() == 16
    assert run_disk_hygiene() == 0
