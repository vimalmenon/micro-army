from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import infisical_client
import main
import pytest
import upstreams
from fastapi.testclient import TestClient
from upstreams import UpstreamConfigError, resolve_secret

from shared.correlation import CorrelationIdMiddleware
from shared.metrics import MetricsMiddleware


def test_default_registry_file_loads_names(monkeypatch):
    monkeypatch.delenv("UPSTREAMS_PATH", raising=False)
    monkeypatch.setattr(upstreams, "resolve_secret", lambda ref: {"ref": ref})

    assert Path(upstreams.DEFAULT_UPSTREAMS_PATH).is_file()
    assert [entry.name for entry in upstreams.load_upstreams()] == [
        "clio",
        "grafana",
        "github",
    ]


def test_lifespan_invokes_registry_loader(monkeypatch):
    loader = MagicMock(return_value=[])
    monkeypatch.setattr(main, "load_upstreams", loader)
    for name in (
        "start_probe_runner",
        "stop_probe_runner",
        "seed_scope_profiles",
        "seed_profile_scopes",
        "migrate_focus_store",
        "seed_parameters",
        "seed_qa_wiki_articles",
    ):
        monkeypatch.setattr(main, name, AsyncMock())

    with TestClient(main.app):
        loader.assert_called_once_with()
        main.seed_profile_scopes.assert_awaited_once_with()
        main.migrate_focus_store.assert_awaited_once_with()
        main.seed_qa_wiki_articles.assert_awaited_once_with()
        assert main.app.state.upstreams == []


def test_validation_failure_aborts_startup(monkeypatch):
    monkeypatch.setattr(
        main,
        "load_upstreams",
        MagicMock(side_effect=UpstreamConfigError("upstream bad invalid")),
    )
    start_probe = AsyncMock()
    monkeypatch.setattr(main, "start_probe_runner", start_probe)

    with pytest.raises(UpstreamConfigError, match="upstream bad invalid"):
        with TestClient(main.app):
            pass

    start_probe.assert_not_awaited()


def test_unknown_secret_failure_warns_and_continues(monkeypatch, tmp_path, caplog):
    path = tmp_path / "upstreams.yaml"
    path.write_text(
        "upstreams:\n"
        "  - name: github\n"
        "    base_url: https://api.github.com\n"
        "    secret_ref: missing/secret\n",
        encoding="utf-8",
    )
    resolver = MagicMock(side_effect=RuntimeError("not found"))
    monkeypatch.setattr(upstreams, "resolve_secret", resolver)

    assert [entry.name for entry in upstreams.load_upstreams(str(path))] == ["github"]
    resolver.assert_called_once_with("missing/secret")
    assert any(
        record.levelname == "WARNING"
        and "upstream 'github' secret_ref 'missing/secret'" in record.getMessage()
        for record in caplog.records
    )

    monkeypatch.setattr(
        main, "load_upstreams", lambda: upstreams.load_upstreams(str(path))
    )
    for name in (
        "start_probe_runner",
        "stop_probe_runner",
        "seed_scope_profiles",
        "seed_profile_scopes",
        "migrate_focus_store",
        "seed_parameters",
        "seed_qa_wiki_articles",
    ):
        monkeypatch.setattr(main, name, AsyncMock())

    async def fail_scope_seeding():
        main.seed_scope_profiles.assert_awaited_once_with()
        raise RuntimeError("Clio offline")

    main.seed_profile_scopes.side_effect = fail_scope_seeding
    main.migrate_focus_store.side_effect = RuntimeError("Clio offline")
    with TestClient(main.app):
        assert [entry.name for entry in main.app.state.upstreams] == ["github"]
        main.seed_parameters.assert_awaited_once_with()
    assert "focus store migration failed: Clio offline" in caplog.text
    assert "oracle profile scope seeding failed: Clio offline" in caplog.text


def test_duplicate_upstream_name_rejected(tmp_path):
    path = tmp_path / "upstreams.yaml"
    path.write_text(
        "upstreams:\n"
        "  - name: athena\n"
        "    base_url: https://first.example.com\n"
        "  - name: athena\n"
        "    base_url: https://second.example.com\n",
        encoding="utf-8",
    )

    with pytest.raises(
        UpstreamConfigError, match="duplicate upstream name.*field 'name'"
    ):
        upstreams.load_upstreams(str(path))


def test_middleware_and_metrics_route_intact():
    middleware = {entry.cls for entry in main.app.user_middleware}
    assert {MetricsMiddleware, CorrelationIdMiddleware} <= middleware
    assert any(
        route.path == "/metrics" and route.include_in_schema is False
        for route in main.app.routes
    )
    assert TestClient(main.app).get("/metrics").status_code == 200


@pytest.fixture
def real_secret_resolver(monkeypatch, _stub_upstream_secret_resolution):
    monkeypatch.setattr(upstreams, "resolve_secret", resolve_secret)


def test_resolve_secret_returns_value_from_infisical(monkeypatch, real_secret_resolver):
    monkeypatch.setattr(infisical_client, "get_access_token", lambda: "tok")
    monkeypatch.setattr(
        infisical_client,
        "list_secrets_at_path",
        lambda token, path: (
            [{"secretKey": "github-token", "secretValue": "abc123"}]
            if path == "/hestia"
            else []
        ),
    )

    assert upstreams.resolve_secret("secrets/hestia/github-token") == {
        "key": "github-token",
        "value": "abc123",
    }


def test_resolve_secret_missing_key_raises_keyerror(monkeypatch, real_secret_resolver):
    monkeypatch.setattr(infisical_client, "get_access_token", lambda: "tok")
    monkeypatch.setattr(
        infisical_client, "list_secrets_at_path", lambda token, path: []
    )

    with pytest.raises(KeyError):
        upstreams.resolve_secret("secrets/hestia/github-token")


def test_resolve_secret_rejects_short_ref(real_secret_resolver):
    with pytest.raises(ValueError):
        upstreams.resolve_secret("just-a-ref")
