from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def db_path(tmp_path) -> str:
    return str(tmp_path / "mnemosyne_test.db")


@pytest.fixture
def client(monkeypatch, db_path: str) -> Generator[TestClient, None, None]:
    import config

    monkeypatch.setattr(config.settings, "db_path", db_path)
    monkeypatch.setattr(config.settings, "api_key", "test-api-key")
    monkeypatch.setattr(config.settings, "qa_api_key", "test-qa-key")

    from main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def headers() -> dict[str, str]:
    return {
        "X-API-Key": "test-api-key",
        "Content-Type": "application/json",
    }
