import inspect
import json
import logging
from io import StringIO
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import main
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from registry import Upstream

from shared.correlation import CorrelationIdMiddleware, get_correlation_id
from shared.log_config import CorrelationIdFilter, JSONFormatter
from shared.metrics import MetricsMiddleware


def test_main_uses_shared_logging_metrics_and_correlation_middleware():
    source = inspect.getsource(main)
    assert 'setup_logging("agora")' in source
    assert "JSONFormatter" not in source
    assert "logging.Formatter" not in source

    assert any(
        getattr(m, "cls", None) is CorrelationIdMiddleware
        for m in main.app.user_middleware
    )
    assert any(
        getattr(m, "cls", None) is MetricsMiddleware for m in main.app.user_middleware
    )
    metrics_routes = [
        r for r in main.app.routes if getattr(r, "path", None) == "/metrics"
    ]
    assert len(metrics_routes) == 1
    assert metrics_routes[0].include_in_schema is False

    assert any(
        isinstance(handler.formatter, JSONFormatter)
        and handler.formatter.service_name == "agora"
        and any(isinstance(f, CorrelationIdFilter) for f in handler.filters)
        for handler in logging.getLogger().handlers
    )


def test_inbound_x_request_id_echoed_and_present_in_emitted_json_log_record(
    monkeypatch,
):
    monkeypatch.setattr(main.settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(main.settings, "cognito_app_client_id", "")
    monkeypatch.setattr(
        main.app.state,
        "registry",
        {
            "clio": Upstream(
                name="clio", base_url="http://clio.test", auth="none", timeout=10
            )
        },
        raising=False,
    )
    seen = {}

    async def fake_proxy(upstream, request):
        seen["incoming"] = request.headers.get("x-request-id")
        seen["context"] = get_correlation_id()
        main.logger.info("proxied request for logging test")
        return JSONResponse({"ok": True})

    monkeypatch.setattr(main, "proxy", fake_proxy)
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.INFO)
    handler.setFormatter(JSONFormatter("agora"))
    handler.addFilter(CorrelationIdFilter())
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        client = TestClient(main.app)
        response = client.get(
            "/v1/clio/items", headers={"X-Request-ID": "log-echo-123"}
        )
    finally:
        root.removeHandler(handler)

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "log-echo-123"
    assert response.headers["X-Correlation-ID"] == "log-echo-123"
    assert seen["incoming"] == "log-echo-123"
    assert seen["context"] == "log-echo-123"

    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    entry = next(
        r for r in records if r["message"] == "proxied request for logging test"
    )
    assert entry["correlation_id"] == "log-echo-123"
    assert entry["service"] == "agora"
    assert entry["level"] == "INFO"


def test_outbound_proxy_call_carries_supplied_x_request_id(monkeypatch):
    monkeypatch.setattr(main.settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(main.settings, "cognito_app_client_id", "")
    monkeypatch.setattr(
        main.app.state,
        "registry",
        {
            "clio": Upstream(
                name="clio", base_url="http://clio.test", auth="none", timeout=10
            )
        },
        raising=False,
    )
    request_mock = AsyncMock(
        return_value=httpx.Response(
            200,
            content=b'{"ok":true}',
            headers={"content-type": "application/json"},
            request=httpx.Request("GET", "http://clio.test/items"),
        )
    )
    client_cls = MagicMock()
    client_cls.return_value.__aenter__.return_value.request = request_mock

    with patch("proxy.httpx.AsyncClient", client_cls):
        response = TestClient(main.app).get(
            "/v1/clio/items", headers={"X-Request-ID": "outbound-777"}
        )

    assert response.status_code == 200
    call = request_mock.await_args
    assert call is not None
    assert call.kwargs["headers"]["X-Request-ID"] == "outbound-777"
    assert call.args[0] == "GET"
    assert call.args[1] == "http://clio.test/items"
