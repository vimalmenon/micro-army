import json
import logging
from functools import partial

import disk_hygiene
import pytest
from disk_hygiene import (
    load_protected_active_versions,
    prune_apt_cache,
    prune_backup_zips,
    prune_npm_cache,
    prune_tools_directory,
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


def _write_tools_facts(path, entries):
    path.write_text(
        json.dumps(
            {
                "schema": 1,
                "packages": {
                    f"pkg-{index}": {"entry": entry, "version": str(index)}
                    for index, entry in enumerate(entries)
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_prune_tools_directory_never_deletes_protected_entries(tmp_path, caplog):
    tools = tmp_path / "tools"
    protected = tools / "node-26.12.1-darwin-x64"
    write_file(protected / "bin" / "node", b"x" * 10)
    stale = tools / "node-old-darwin-x64"
    write_file(stale / "bin" / "node", b"y" * 20)
    write_file(tools / "facts.json", b"{}")
    write_file(tools / ".install.lock", b"")
    facts = _write_tools_facts(tmp_path / "facts.json", ["node-26.12.1-darwin-x64"])

    with caplog.at_level(logging.INFO, logger="disk_hygiene"):
        freed = prune_tools_directory(tools, facts)

    assert freed == 20
    assert protected.exists()
    assert (protected / "bin" / "node").read_bytes() == b"x" * 10
    assert not stale.exists()
    assert (tools / "facts.json").exists()
    assert (tools / ".install.lock").exists()
    assert "freed_bytes=20" in caplog.text
    assert "protected=1" in caplog.text
    assert "candidates=1" in caplog.text
    assert prune_tools_directory(tools, facts) == 0


def test_prune_tools_directory_dry_run_reports_without_deleting(tmp_path, caplog):
    tools = tmp_path / "tools"
    protected = tools / "uv-0.13.5-darwin-x64"
    write_file(protected / "uv", b"p" * 5)
    stale = tools / "uv-0.12.0-darwin-x64"
    write_file(stale / "uv", b"s" * 30)
    facts = _write_tools_facts(tmp_path / "facts.json", ["uv-0.13.5-darwin-x64"])

    with caplog.at_level(logging.INFO, logger="disk_hygiene"):
        freed = prune_tools_directory(tools, facts, dry_run=True)

    assert freed == 30
    assert (stale / "uv").exists()
    assert (protected / "uv").exists()
    assert "dry_run" in caplog.text
    assert "candidates=1" in caplog.text
    assert "protected=1" in caplog.text
    assert "freed_bytes=30" in caplog.text


def test_prune_tools_directory_missing_directory_is_noop(tmp_path):
    missing = tmp_path / "missing-tools"
    facts = _write_tools_facts(tmp_path / "facts.json", ["node-active"])

    assert prune_tools_directory(missing, facts) == 0
    assert not missing.exists()


def test_prune_tools_directory_fail_closed_when_facts_missing(tmp_path, caplog):
    tools = tmp_path / "tools"
    stale = tools / "stale-entry"
    write_file(stale / "file", b"z" * 12)
    missing_facts = tmp_path / "missing-facts.json"

    with caplog.at_level(logging.WARNING, logger="disk_hygiene"):
        freed = prune_tools_directory(tools, missing_facts)

    assert freed == 0
    assert stale.exists()
    assert "facts_unavailable" in caplog.text
    assert "skipped=" in caplog.text


def test_prune_tools_directory_fail_closed_when_facts_unparseable(tmp_path, caplog):
    tools = tmp_path / "tools"
    stale = tools / "stale-entry"
    write_file(stale / "file", b"z" * 12)
    facts = tmp_path / "facts.json"
    facts.write_text("{not : valid json", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="disk_hygiene"):
        freed = prune_tools_directory(tools, facts)

    assert freed == 0
    assert stale.exists()
    assert "facts_unavailable" in caplog.text

    facts.write_text(json.dumps({"packages": ["not", "a", "dict"]}), encoding="utf-8")
    assert prune_tools_directory(tools, facts) == 0
    assert stale.exists()


def test_prune_tools_directory_default_path_uses_home_with_tmp_fixture(
    tmp_path, monkeypatch
):
    fake_home = tmp_path / "home"
    tools = fake_home / ".hermes" / "tools"
    protected = tools / "python-3.14.9-darwin-x64"
    write_file(protected / "python", b"a" * 4)
    stale = tools / "python-3.13.0-darwin-x64"
    write_file(stale / "python", b"b" * 9)
    facts = _write_tools_facts(tmp_path / "facts.json", ["python-3.14.9-darwin-x64"])
    monkeypatch.setattr(disk_hygiene.Path, "home", classmethod(lambda cls: fake_home))

    assert prune_tools_directory(facts_path=facts) == 9
    assert protected.exists()
    assert not stale.exists()


def test_prune_tools_alias_exists():
    assert disk_hygiene.prune_tools is prune_tools_directory
