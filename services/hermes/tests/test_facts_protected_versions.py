"""Tests for the facts.json protected active-version parser."""

from __future__ import annotations

import json
from pathlib import Path
from typing import get_type_hints

import disk_hygiene


def _write_facts(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_loads_protected_active_version_entries(tmp_path):
    facts = _write_facts(
        tmp_path / "facts.json",
        {
            "schema": 1,
            "packages": {
                "chromium": {
                    "entry": "chromium-1254",
                    "version": "1254+158.0.8127.88",
                },
                "node": {
                    "entry": "node-26.12.1-darwin-x64",
                    "version": "26.12.1",
                },
            },
        },
    )

    assert disk_hygiene.load_protected_active_versions(facts) == {
        "chromium-1254",
        "node-26.12.1-darwin-x64",
    }


def test_reads_module_default_facts_path(tmp_path, monkeypatch):
    facts = _write_facts(
        tmp_path / "facts.json",
        {"packages": {"uv": {"entry": "uv-0.13.5-darwin-x64"}}},
    )
    monkeypatch.setattr(disk_hygiene, "FACTS_PATH", facts)

    assert disk_hygiene.load_protected_active_versions() == {"uv-0.13.5-darwin-x64"}
    assert disk_hygiene.get_protected_active_versions() == {"uv-0.13.5-darwin-x64"}


def test_handles_utf8_bom_and_skips_malformed_package_entries(tmp_path):
    facts = tmp_path / "facts.json"
    facts.write_text(
        json.dumps(
            {
                "packages": {
                    "good": {"entry": " good-1.0-darwin-x64 "},
                    "not-a-dict": "garbage",
                    "missing-entry": {"version": "1.0"},
                    "blank-entry": {"entry": "   "},
                    "non-string-entry": {"entry": 123},
                }
            }
        ),
        encoding="utf-8-sig",
    )

    assert disk_hygiene.load_protected_active_versions(facts) == {"good-1.0-darwin-x64"}


def test_missing_facts_file_returns_empty_set(tmp_path):
    missing = tmp_path / "does-not-exist" / "facts.json"

    assert disk_hygiene.load_protected_active_versions(missing) == set()


def test_malformed_json_returns_empty_set(tmp_path):
    facts = tmp_path / "facts.json"
    facts.write_text("{not : valid json", encoding="utf-8")

    assert disk_hygiene.load_protected_active_versions(facts) == set()


def test_non_dict_root_or_packages_returns_empty_set(tmp_path):
    list_root = _write_facts(tmp_path / "list.json", ["not", "a", "dict"])
    bad_packages = _write_facts(
        tmp_path / "bad-packages.json", {"packages": ["not", "a", "dict"]}
    )
    no_packages = _write_facts(tmp_path / "no-packages.json", {"schema": 1})

    assert disk_hygiene.load_protected_active_versions(list_root) == set()
    assert disk_hygiene.load_protected_active_versions(bad_packages) == set()
    assert disk_hygiene.load_protected_active_versions(no_packages) == set()


def test_public_helper_has_docstring_and_set_return_annotation():
    assert disk_hygiene.load_protected_active_versions.__doc__
    assert (
        get_type_hints(disk_hygiene.load_protected_active_versions)["return"]
        == set[str]
    )
