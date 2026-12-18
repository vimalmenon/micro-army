import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

YAML_PATH = Path(__file__).resolve().parents[1] / "upstreams.yaml"


@pytest.fixture
def upstreams_module(monkeypatch):
    loader_path = Path(__file__).resolve().parents[2] / "agora" / "src" / "upstreams.py"
    spec = importlib.util.spec_from_file_location("agora_upstreams", loader_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def test_upstreams_yaml_contains_required_fields_and_unique_names():
    assert YAML_PATH.is_file()
    data = yaml.safe_load(YAML_PATH.read_text(encoding="utf-8"))
    upstreams = data["upstreams"]
    assert isinstance(upstreams, list) and upstreams
    required = {
        "name",
        "base_url",
        "auth_mode",
        "timeout",
        "cache_ttl",
        "rate_limit",
    }
    for entry in upstreams:
        assert isinstance(entry, dict)
        assert required <= set(entry)
        if entry["auth_mode"] != "none":
            assert isinstance(entry.get("secret_ref"), str) and entry["secret_ref"]
        rate_limit = entry["rate_limit"]
        assert isinstance(rate_limit, dict)
        requests_per_minute = rate_limit["requests_per_minute"]
        assert isinstance(requests_per_minute, int) and requests_per_minute > 0

    names = [entry["name"] for entry in upstreams]
    assert len(names) == len(set(names))
    assert names == ["clio", "grafana", "github"]


def test_upstreams_yaml_parses_successfully_with_validated_loader(upstreams_module):
    entries = upstreams_module.load_upstreams(str(YAML_PATH))
    assert len(entries) == 3
    assert [entry.name for entry in entries] == ["clio", "grafana", "github"]
    assert len({entry.name for entry in entries}) == 3
    assert all(
        entry.base_url
        and entry.timeout > 0
        and entry.cache_ttl >= 0
        and entry.rate_limit is not None
        and (entry.auth_mode.value == "none" or entry.secret_ref)
        for entry in entries
    )
    assert entries[0].auth_mode.value == "none"
    assert entries[1].auth_mode.value == "bearer"
    assert entries[1].rate_limit.requests_per_minute == 120
    assert entries[1].rate_limit.burst == 20


def test_upstreams_yaml_has_no_duplicate_names(upstreams_module):
    data = yaml.safe_load(YAML_PATH.read_text(encoding="utf-8"))
    names = [entry["name"] for entry in data["upstreams"]]
    assert len(names) == len(set(names))
    upstreams_module.load_upstreams(str(YAML_PATH))
