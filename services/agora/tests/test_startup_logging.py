import logging

from fastapi.testclient import TestClient

import main
from config import settings
from registry import Upstream, load_upstreams


def _write_upstreams(tmp_path, *, include_alpha=False):
    path = tmp_path / "upstreams.yaml"
    text = (
        "upstreams:\n"
        "  - name: zeta\n"
        "    base_url: https://zeta.example\n"
        "    secret_ref: vault://agora/zeta\n"
        "    token: resolved-token-xyz\n"
        "    password: resolved-pass-abc\n"
    )
    if include_alpha:
        text += "  - name: alpha\n    base_url: https://alpha.example\n"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_startup_log_includes_count_and_names_only(monkeypatch, caplog, tmp_path):
    monkeypatch.setattr(
        settings, "upstreams_path", _write_upstreams(tmp_path, include_alpha=True)
    )

    with caplog.at_level(logging.INFO, logger=main.logger.name):
        with TestClient(main.app):
            pass

    assert "Agora started with 2 upstream(s): alpha, zeta" in caplog.messages
    assert "vault://" not in caplog.text
    assert "resolved-token-xyz" not in caplog.text
    assert "resolved-pass-abc" not in caplog.text


def test_upstream_repr_redacts_credentials():
    upstream = Upstream(
        name="github",
        base_url="https://api.github.com",
        auth="bearer",
        timeout=15,
        secret_ref="vault://agora/github",
        token="resolved-token-xyz",
        password="resolved-pass-abc",
    )
    result = repr(upstream)
    assert "resolved-token-xyz" not in result
    assert "resolved-pass-abc" not in result
    assert "credentials=<redacted>" in result
    assert "vault://agora/github" in result
    assert "name='github'" in result


def test_settings_repr_redacts_credential_values(monkeypatch):
    monkeypatch.setattr(settings, "cognito_client_value", "resolved-config-value")
    result = repr(settings)
    assert "resolved-config-value" not in result
    assert "cognito_client_value=<redacted>" in result
    assert "service_port" in result
    assert "upstreams_path" in result


def test_load_upstreams_populates_credentials_privately(tmp_path):
    upstream = load_upstreams(_write_upstreams(tmp_path))["zeta"]
    assert upstream.secret_ref == "vault://agora/zeta"
    assert upstream.token == "resolved-token-xyz"
    assert upstream.password == "resolved-pass-abc"
    assert upstream.token not in repr(upstream)
    assert upstream.password not in repr(upstream)
