import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from src.main import app as hestia_app


def test_sophia_proxy_reaches_hestia_and_enforces_admin(
    _cognito_configured, admin_headers
):
    proxy_path = Path(__file__).resolve().parents[2] / "sophia" / "src" / "main.py"
    spec = importlib.util.spec_from_file_location("sophia_proxy", proxy_path)
    assert spec is not None
    assert spec.loader is not None
    proxy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proxy)

    async def hestia_client():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=hestia_app)
        ) as client:
            yield client

    proxy.app.dependency_overrides[proxy._client] = hestia_client
    try:
        with TestClient(proxy.app) as client:
            assert (
                client.post("/ask-logs", json={"question": "errors"}).status_code == 401
            )
            with (
                patch(
                    "sophia_routes.rag_client.ask_logs",
                    new=AsyncMock(return_value={"answer": "answer", "sources": []}),
                ),
            ):
                response = client.post(
                    "/ask-logs", json={"question": "errors"}, headers=admin_headers
                )
            assert response.status_code == 200
            assert response.json()["answer"] == "answer"
            redirect = client.post("/ask/", follow_redirects=False)
            assert redirect.status_code == 307
            assert redirect.headers["location"] == "http://testserver/ask"
    finally:
        proxy.app.dependency_overrides.clear()
