import asyncio
import logging
import os
import sys
import tempfile
import types
from unittest.mock import AsyncMock

import pytest

from upstreams import (
    AuthMode,
    UpstreamConfigError,
    UpstreamEntry,
    load_upstreams,
    load_upstreams_by_name,
    resolve_upstream_secrets,
)

_SEEDED_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "src", "upstreams.yaml")
)


def _write(text: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".yaml")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def _error_records(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_load_upstreams_parses_valid_yaml_into_validated_model_instances(caplog):
    path = _write(
        "upstreams:\n"
        "  - name: clio\n"
        "    base_url: http://clio.microservices.svc.cluster.local:8000\n"
        "    auth_mode: bearer\n"
        "    secret_ref: secrets/clio-token\n"
        "    timeout: 12.5\n"
        "    cache_ttl: 30\n"
        "    rate_limit:\n"
        "      requests_per_minute: 120\n"
        "      burst: 20\n"
        "  - name: github\n"
        "    base_url: https://api.github.com\n"
    )
    try:
        with caplog.at_level(logging.INFO, logger="upstreams"):
            entries = load_upstreams(path)
    finally:
        os.unlink(path)

    assert len(entries) == 2
    assert all(isinstance(entry, UpstreamEntry) for entry in entries)
    clio, github = entries
    assert clio.name == "clio"
    assert clio.base_url == "http://clio.microservices.svc.cluster.local:8000"
    assert clio.auth_mode is AuthMode.bearer
    assert clio.secret_ref == "secrets/clio-token"
    assert clio.timeout == 12.5
    assert clio.cache_ttl == 30
    assert clio.rate_limit is not None
    assert clio.rate_limit.requests_per_minute == 120
    assert clio.rate_limit.burst == 20
    assert github.auth_mode is AuthMode.none
    assert github.timeout == 15.0
    assert github.cache_ttl == 0
    assert any(
        record.levelno == logging.INFO and "loaded 2 upstream(s)" in record.getMessage()
        for record in caplog.records
    )


def test_load_upstreams_loads_seeded_agora_registry():
    entries = load_upstreams(_SEEDED_PATH)

    assert {entry.name for entry in entries} == {"clio", "grafana", "github"}
    for entry in entries:
        assert entry.auth_mode is AuthMode.none
        assert entry.timeout > 0


def test_load_upstreams_by_name_returns_validated_entries_keyed_by_name():
    path = _write(
        "upstreams:\n"
        "  - name: clio\n"
        "    base_url: http://clio:8000\n"
        "  - name: github\n"
        "    base_url: https://api.github.com\n"
    )
    try:
        by_name = load_upstreams_by_name(path)
    finally:
        os.unlink(path)

    assert set(by_name) == {"clio", "github"}
    assert all(isinstance(entry, UpstreamEntry) for entry in by_name.values())


def test_duplicate_upstream_names_rejected_naming_duplicate(caplog):
    path = _write(
        "upstreams:\n"
        "  - name: clio\n"
        "    base_url: http://clio:8000\n"
        "  - name: clio\n"
        "    base_url: http://clio:8001\n"
    )
    try:
        with caplog.at_level(logging.ERROR, logger="upstreams"):
            with pytest.raises(UpstreamConfigError) as excinfo:
                load_upstreams(path)
    finally:
        os.unlink(path)

    assert "duplicate upstream name 'clio'" in str(excinfo.value)
    assert "name" in str(excinfo.value)
    assert any(
        "duplicate upstream name 'clio'" in record.getMessage()
        for record in _error_records(caplog)
    )


@pytest.mark.parametrize(
    ("entry_yaml", "upstream_name", "field"),
    [
        (
            "  - name: clio\n    base_url: ftp://clio:8000\n",
            "clio",
            "base_url",
        ),
        (
            "  - name: clio\n    base_url: http://:8000\n",
            "clio",
            "base_url",
        ),
        (
            "  - name: clio\n    base_url: http://clio:8000\n    auth_mode: kerberos\n",
            "clio",
            "auth_mode",
        ),
        (
            "  - name: clio\n    base_url: http://clio:8000\n    timeout: 0\n",
            "clio",
            "timeout",
        ),
        (
            "  - name: clio\n    base_url: http://clio:8000\n    cache_ttl: -1\n",
            "clio",
            "cache_ttl",
        ),
        (
            "  - name: clio\n    base_url: http://clio:8000\n    unexpected_key: 1\n",
            "clio",
            "unexpected_key",
        ),
        (
            "  - base_url: http://clio:8000\n",
            "#0",
            "name",
        ),
        (
            "  - name: clio\n    base_url: http://clio:8000\n"
            "    rate_limit:\n      requests_per_minute: 0\n",
            "clio",
            "rate_limit",
        ),
    ],
)
def test_malformed_entry_names_upstream_and_field_and_logs_error(
    caplog, entry_yaml, upstream_name, field
):
    path = _write("upstreams:\n" + entry_yaml)
    try:
        with caplog.at_level(logging.ERROR, logger="upstreams"):
            with pytest.raises(UpstreamConfigError) as excinfo:
                load_upstreams(path)
    finally:
        os.unlink(path)

    message = str(excinfo.value)
    assert f"upstream '{upstream_name}'" in message
    assert field in message
    errors = _error_records(caplog)
    assert errors, "expected logger.error before raising"
    assert any(message in record.getMessage() for record in errors)


def test_missing_file_and_invalid_yaml_log_error_and_raise(caplog):
    missing = os.path.join(tempfile.gettempdir(), "does-not-exist-upstreams.yaml")
    with caplog.at_level(logging.ERROR, logger="upstreams"):
        with pytest.raises(UpstreamConfigError):
            load_upstreams(missing)
    assert any("not found" in record.getMessage() for record in _error_records(caplog))

    caplog.clear()
    path = _write("upstreams: [\n")
    try:
        with caplog.at_level(logging.ERROR, logger="upstreams"):
            with pytest.raises(UpstreamConfigError):
                load_upstreams(path)
    finally:
        os.unlink(path)
    assert any(
        "YAML parse error" in record.getMessage() for record in _error_records(caplog)
    )


def test_upstreams_must_be_a_list(caplog):
    path = _write("upstreams: clio\n")
    try:
        with caplog.at_level(logging.ERROR, logger="upstreams"):
            with pytest.raises(UpstreamConfigError) as excinfo:
                load_upstreams(path)
    finally:
        os.unlink(path)

    assert "upstreams" in str(excinfo.value)
    assert _error_records(caplog)


def test_resolve_upstream_secrets_resolves_known_references_with_async_resolver(caplog):
    path = _write(
        "upstreams:\n"
        "  - name: clio\n"
        "    base_url: http://clio:8000\n"
        "    auth_mode: bearer\n"
        "    secret_ref: secrets/clio-token\n"
        "  - name: github\n"
        "    base_url: https://api.github.com\n"
    )
    try:
        entries = load_upstreams(path)
    finally:
        os.unlink(path)
    resolver = AsyncMock(return_value={"token": "resolved-value"})

    with caplog.at_level(logging.INFO, logger="upstreams"):
        resolved = asyncio.run(resolve_upstream_secrets(entries, resolver=resolver))

    resolver.assert_awaited_once_with("secrets/clio-token")
    assert resolved == {"clio": {"token": "resolved-value"}}
    assert any(
        record.levelno == logging.INFO
        and "resolved 1 upstream secret reference(s)" in record.getMessage()
        for record in caplog.records
    )


def test_resolve_upstream_secrets_unknown_reference_raises_naming_upstream_and_secret_ref(
    caplog,
):
    path = _write(
        "upstreams:\n"
        "  - name: clio\n"
        "    base_url: http://clio:8000\n"
        "    auth_mode: bearer\n"
        "    secret_ref: secrets/missing-token\n"
    )
    try:
        entries = load_upstreams(path)
    finally:
        os.unlink(path)
    resolver = AsyncMock(side_effect=KeyError("missing secret"))

    with caplog.at_level(logging.ERROR, logger="upstreams"):
        with pytest.raises(UpstreamConfigError) as excinfo:
            asyncio.run(resolve_upstream_secrets(entries, resolver=resolver))

    resolver.assert_awaited_once_with("secrets/missing-token")
    message = str(excinfo.value)
    assert "upstream 'clio'" in message
    assert "secret_ref" in message
    assert "secrets/missing-token" in message
    assert "unknown secret reference" in message
    errors = _error_records(caplog)
    assert any(message in record.getMessage() for record in errors)


def test_resolve_upstream_secrets_none_payload_treated_as_unknown(caplog):
    path = _write(
        "upstreams:\n"
        "  - name: github\n"
        "    base_url: https://api.github.com\n"
        "    secret_ref: secrets/github-token\n"
    )
    try:
        entries = load_upstreams(path)
    finally:
        os.unlink(path)
    resolver = AsyncMock(return_value=None)

    with caplog.at_level(logging.ERROR, logger="upstreams"):
        with pytest.raises(UpstreamConfigError) as excinfo:
            asyncio.run(resolve_upstream_secrets(entries, resolver=resolver))

    message = str(excinfo.value)
    assert "upstream 'github'" in message
    assert "secret_ref" in message
    assert "secrets/github-token" in message
    assert any(message in record.getMessage() for record in _error_records(caplog))


def test_resolve_upstream_secrets_skips_entries_without_secret_ref():
    path = _write(
        "upstreams:\n" "  - name: grafana\n" "    base_url: http://grafana:3000\n"
    )
    try:
        entries = load_upstreams(path)
    finally:
        os.unlink(path)
    resolver = AsyncMock(return_value={"token": "unused"})

    resolved = asyncio.run(resolve_upstream_secrets(entries, resolver=resolver))

    resolver.assert_not_awaited()
    assert resolved == {}


def test_resolve_upstream_secrets_default_resolver_uses_shared_secret_manager(
    monkeypatch,
):
    path = _write(
        "upstreams:\n"
        "  - name: clio\n"
        "    base_url: http://clio:8000\n"
        "    auth_mode: bearer\n"
        "    secret_ref: prod/clio-token\n"
    )
    try:
        entries = load_upstreams(path)
    finally:
        os.unlink(path)
    calls = []

    class _FakeSecretsManager:
        @staticmethod
        def get_secret(secret_id):
            calls.append(secret_id)
            return {"token": "from-shared"}

    fake_module = types.ModuleType("shared.secret_manager")
    fake_module.SecretsManager = _FakeSecretsManager
    monkeypatch.setitem(sys.modules, "shared.secret_manager", fake_module)

    resolved = asyncio.run(resolve_upstream_secrets(entries))

    assert calls == ["prod/clio-token"]
    assert resolved == {"clio": {"token": "from-shared"}}
