import json
from pathlib import Path
from typing import get_type_hints

import disk_hygiene


def _write_facts(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_loads_protected_set_and_failure_flag_false(tmp_path):
    facts = _write_facts(
        tmp_path / "facts.json",
        {
            "packages": {
                "node": {"entry": "node-26.12.1-darwin-x64", "version": "26.12.1"},
                "uv": {"entry": " uv-0.13.5-darwin-x64 "},
                "bad": "not-a-dict",
                "blank": {"entry": "   "},
                "missing": {"version": "1.0"},
            }
        },
    )

    result = disk_hygiene.load_facts_protected_versions(facts)

    assert result.protected == {"node-26.12.1-darwin-x64", "uv-0.13.5-darwin-x64"}
    assert result.failed is False
    assert result.ok is True
    assert tuple(result) == (result.protected, False)
    assert disk_hygiene.facts_pruning_allowed(facts) is True


def test_missing_facts_returns_empty_set_and_failure_flag(tmp_path):
    missing = tmp_path / "missing" / "facts.json"

    result = disk_hygiene.load_facts_protected_versions(missing)

    assert result.protected == set()
    assert result.failed is True
    assert result.ok is False
    assert disk_hygiene.facts_pruning_allowed(missing) is False
    assert disk_hygiene.load_protected_active_versions(missing) == set()


def test_unparseable_or_malformed_facts_returns_failure_flag(tmp_path):
    unparseable = tmp_path / "bad.json"
    unparseable.write_text("{not : valid json", encoding="utf-8")
    list_root = _write_facts(tmp_path / "list.json", ["not", "a", "dict"])
    bad_packages = _write_facts(
        tmp_path / "bad-packages.json", {"packages": ["not", "a", "dict"]}
    )

    for path in (unparseable, list_root, bad_packages):
        result = disk_hygiene.load_facts_protected_versions(path)
        assert result.protected == set()
        assert result.failed is True
        assert disk_hygiene.facts_pruning_allowed(path) is False


def test_default_facts_path_uses_module_constant(tmp_path, monkeypatch):
    facts = _write_facts(
        tmp_path / "facts.json", {"packages": {"uv": {"entry": "uv-active"}}}
    )
    monkeypatch.setattr(disk_hygiene, "FACTS_PATH", facts)

    result = disk_hygiene.load_facts()

    assert result.protected == {"uv-active"}
    assert result.failed is False


def test_loader_aliases_docstring_and_type_annotations(tmp_path):
    facts = _write_facts(tmp_path / "facts.json", {"packages": {}})
    for alias in (
        disk_hygiene.load_facts,
        disk_hygiene.load_facts_status,
        disk_hygiene.load_facts_with_status,
        disk_hygiene.read_facts_protected,
        disk_hygiene.load_protected_active_versions_with_status,
        disk_hygiene.load_protected_active_versions_with_failure_flag,
        disk_hygiene.load_protected_versions_with_status,
    ):
        assert alias is disk_hygiene.load_facts_protected_versions
    assert disk_hygiene.load_facts_protected_versions.__doc__
    hints = get_type_hints(disk_hygiene.load_facts_protected_versions)
    assert hints["return"] is disk_hygiene.FactsLoadResult
    assert disk_hygiene.load_facts_protected_versions(facts).failed is False
