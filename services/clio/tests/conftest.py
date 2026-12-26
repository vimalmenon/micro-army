"""Shared fixtures for clio tests."""

from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from config import Settings
from main import app, storage


@pytest.fixture(autouse=True)
def reset_storage_singletons():
    """Reset the storage singletons between tests."""
    from dynamo_client import DynamoClient
    from pg_store import PgStore

    DynamoClient._instance = None
    PgStore._instance = None
    yield


@pytest.fixture
def mock_settings():
    """Provide test settings that don't require real AWS credentials."""
    return Settings(
        aws_access_key_id="test-key",
        aws_secret_access_key="test-secret",
        aws_region="us-east-1",
        dynamo_endpoint_url="http://localhost:8000",
        dynamo_table_name="vimal",
    )


@pytest.fixture
def mock_dynamo_client() -> Generator[MagicMock, None, None]:
    """Mock the DynamoClient singleton so no real AWS calls are made."""
    with patch("main.DynamoClient") as mock_cls:
        instance = mock_cls.return_value
        instance.get_item.return_value = None
        instance.put_item.return_value = {"app": "message", "id": "test", "data": "value"}
        instance.update_item.return_value = {"app": "message", "data": "updated"}
        instance.delete_item.return_value = True
        instance.query.return_value = [{"app": "message", "id": "a"}, {"app": "message", "id": "b"}]
        instance.scan.return_value = [{"app": "x"}, {"app": "y"}, {"app": "z"}]
        yield instance


@pytest.fixture
def client(mock_dynamo_client: MagicMock) -> TestClient:
    """FastAPI TestClient with a mocked DynamoClient singleton."""
    # Re-create the singleton so main.storage points to our mock
    import main as main_module

    main_module.storage = mock_dynamo_client

    with TestClient(app) as c:
        yield c


@pytest.fixture
def async_mock_store() -> MagicMock:
    """Provide a store with async writes and a synchronous query."""
    store = MagicMock()
    store.update_item = AsyncMock(return_value={"Attributes": {}})
    store.query = MagicMock(return_value=[])
    store.put_item = AsyncMock(return_value={})
    return store


@pytest.fixture
def mock_store(async_mock_store: MagicMock) -> MagicMock:
    return async_mock_store


@pytest.fixture
def unparented_backfill_store(async_mock_store: MagicMock) -> MagicMock:
    return async_mock_store
