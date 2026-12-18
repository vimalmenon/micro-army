from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import main
import pytest
import upstreams
from fastapi.testclient import TestClient
from upstreams import UpstreamConfigError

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
        "seed_parameters",
    ):
        monkeypatch.setattr(main, name, AsyncMock())

    with TestClient(main.app):
        loader.assert_called_once_with()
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

    with caplog.at_level("WARNING", logger=upstreams.__name__):
        entries = upstreams.load_upstreams(str(path))

    assert [entry.name for entry in entries] == ["github"]
    resolver.assert_called_once_with("missing/secret")
    assert (
        upstreams.__name__,
        30,
        "upstream 'github' secret_ref 'missing/secret' could not be resolved",
    ) in caplog.record_tuples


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
