import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import integration_routes
import rag_proxy

PATH = "/api/v1/integrations/webpush/test-upstream"


def test_upstream_test_endpoint_requires_admin(client, _cognito_configured):
    assert client.post(PATH).status_code == 401
    assert client.post(PATH, headers=client.headers if False else {}).status_code == 401


def test_upstream_test_endpoint_rejects_non_admin(
    client, _cognito_configured, non_admin_headers
):
    assert client.post(PATH, headers=non_admin_headers).status_code == 403


def test_admin_upstream_test_returns_fail_soft_result(client, admin_headers):
    result = {
        "integration_id": "webpush",
        "success": True,
        "message": "Upstream integration test succeeded",
        "details": {"status_code": 200},
        "tested_at": "2026-01-01T00:00:00+00:00",
    }
    with patch(
        "integration_routes.test_integration_upstream",
        new=AsyncMock(return_value=result),
    ) as upstream:
        response = client.post(PATH, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == result
    upstream.assert_awaited_once_with("webpush")


def test_endpoint_catches_broad_exception_and_logs_error(caplog):
    with (
        patch(
            "integration_routes.test_integration_upstream",
            new=AsyncMock(side_effect=RuntimeError("rag exploded")),
        ),
        caplog.at_level(logging.ERROR, logger="integration_routes"),
    ):
        result = asyncio.run(
            integration_routes.test_integration_upstream_endpoint("github")
        )

    assert result["integration_id"] == "github"
    assert result["success"] is False
    assert "rag exploded" in result["message"]
    assert result["details"] == {"error": "rag exploded"}
    assert result["tested_at"]
    assert any(
        "github" in record.getMessage() and "rag exploded" in record.getMessage()
        for record in caplog.records
    )


def test_rag_proxy_upstream_helper_success_and_status_failure():
    response = SimpleNamespace(status_code=200)

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers):
            assert url.endswith("/rag/integrations/github/test")
            return response

    with patch.object(rag_proxy.httpx, "AsyncClient", return_value=FakeClient()):
        result = asyncio.run(rag_proxy.test_integration_upstream("github"))

    assert result["success"] is True
    assert result["details"] == {"status_code": 200}
    assert result["tested_at"]

    response.status_code = 503
    with patch.object(rag_proxy.httpx, "AsyncClient", return_value=FakeClient()):
        failed = asyncio.run(rag_proxy.test_integration_upstream("github"))

    assert failed["success"] is False
    assert "503" in failed["message"]


def test_rag_proxy_upstream_helper_fail_soft_logs_error(caplog):
    class ExplodingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers):
            raise RuntimeError("connection refused")

    with (
        patch.object(rag_proxy.httpx, "AsyncClient", return_value=ExplodingClient()),
        caplog.at_level(logging.ERROR, logger="rag_proxy"),
    ):
        result = asyncio.run(rag_proxy.test_integration_upstream("github"))

    assert result["success"] is False
    assert "connection refused" in result["message"]
    assert result["details"] == {"error": "connection refused"}
    assert any(
        "github" in record.getMessage() and "connection refused" in record.getMessage()
        for record in caplog.records
    )
