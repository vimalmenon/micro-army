from collections.abc import Generator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from moto import mock_aws


@pytest.fixture(autouse=True)
def reset_ux_review_state():
    """Reset UX review state between tests."""
    from utils.rate_limiter import reset_rate_limit

    reset_rate_limit()

    # Also reset the in-memory review store
    import main

    main._ux_review_store.clear()

    yield

    reset_rate_limit()
    main._ux_review_store.clear()


@pytest.fixture
def sqlite_db_path(tmp_path) -> str:
    return str(tmp_path / "mnemosyne_test.db")


@pytest.fixture
def dynamo_table(monkeypatch) -> Generator[str, None, None]:
    import config
    import dynamo_store

    table_name = f"mnemosyne-test-{uuid4().hex[:8]}"
    for name, value in {
        "dynamo_table": table_name,
        "aws_region": "us-east-1",
        "aws_access_key_id": "testing",
        "aws_secret_access_key": "testing",
        "dynamo_endpoint_url": None,
        "store_backend": "dynamo",
    }.items():
        monkeypatch.setattr(config.settings, name, value)

    with mock_aws():
        dynamo_store.ensure_table()
        yield table_name


@pytest.fixture
def client(
    monkeypatch, dynamo_table: str, sqlite_db_path: str
) -> Generator[TestClient, None, None]:
    import config

    monkeypatch.setattr(config.settings, "db_path", sqlite_db_path)
    monkeypatch.setattr(config.settings, "api_key", "test-api-key")
    monkeypatch.setattr(config.settings, "qa_api_key", "test-qa-key")

    from main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def sqlite_client(
    monkeypatch, sqlite_db_path: str
) -> Generator[TestClient, None, None]:
    import config

    monkeypatch.setattr(config.settings, "db_path", sqlite_db_path)
    monkeypatch.setattr(config.settings, "store_backend", "sqlite")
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
