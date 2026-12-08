"""Conftest — fixtures for Sophia tests."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app():
    """Import the app fresh for each test."""
    from src.main import app
    return app


@pytest.fixture
def client(app):
    """FastAPI TestClient."""
    with TestClient(app) as c:
        yield c


@pytest.fixture
def mock_athena_http():
    """Mock httpx.AsyncClient inside the athena client (search + fetch)."""
    def _make(get_status: int = 200, get_payload: dict | None = None):
        mock_resp = MagicMock()
        mock_resp.status_code = get_status
        mock_resp.json.return_value = get_payload or {}

        patcher = patch("athena_client.httpx.AsyncClient")
        mock_client = patcher.start()
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(return_value=mock_resp)
        yield mock_client
        patcher.stop()

    return _make


@pytest.fixture
def mock_pythia_http():
    """Mock httpx.AsyncClient inside the pythia client (generate)."""
    def _make(post_status: int = 200, post_payload: dict | None = None):
        mock_resp = MagicMock()
        mock_resp.status_code = post_status
        mock_resp.json.return_value = post_payload or {}

        patcher = patch("pythia_client.httpx.AsyncClient")
        mock_client = patcher.start()
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)
        yield mock_client
        patcher.stop()

    return _make
