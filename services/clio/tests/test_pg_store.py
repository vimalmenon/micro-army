"""Tests for PostgreSQL KV store backend."""

import pytest
from unittest.mock import Mock, patch, MagicMock
from pg_store import PgStore
from config import settings


@pytest.fixture
def mock_settings():
    """Mock settings for testing."""
    with patch('pg_store.settings') as mock:
        mock.pg_host = "localhost"
        mock.pg_port = 5432
        mock.pg_dbname = "test_clio"
        mock.pg_user = "test_user"
        mock.pg_password = "test_pass"
        mock.pg_table_name = "test_kv_store"
        yield mock


@pytest.fixture
def pg_store(mock_settings):
    """Create a PgStore instance with mocked settings."""
    # Reset singleton for testing
    PgStore._instance = None
    store = PgStore()
    yield store
    PgStore._instance = None


@pytest.fixture
def mock_connection():
    """Mock database connection."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    return mock_conn, mock_cursor


def test_get_item_success(pg_store, mock_connection):
    """Test successful get_item."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchone.return_value = ("test_app", "test_id", {"field1": "value1", "field2": 42})
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.get_item("ignored_table", {"app": "test_app", "id": "test_id"})
    
    assert result is not None
    assert result["app"] == "test_app"
    assert result["id"] == "test_id"
    assert result["field1"] == "value1"
    assert result["field2"] == 42


def test_get_item_not_found(pg_store, mock_connection):
    """Test get_item when item doesn't exist."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchone.return_value = None
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.get_item("ignored_table", {"app": "test_app", "id": "missing_id"})
    
    assert result is None


def test_get_item_missing_key(pg_store):
    """Test get_item with missing app or id."""
    result = pg_store.get_item("ignored_table", {"app": "test_app"})
    assert result is None
    
    result = pg_store.get_item("ignored_table", {"id": "test_id"})
    assert result is None


def test_put_item_success(pg_store, mock_connection):
    """Test successful put_item."""
    mock_conn, mock_cursor = mock_connection
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        item = {"app": "test_app", "id": "test_id", "field1": "value1"}
        result = pg_store.put_item("ignored_table", item)
    
    assert result == item
    # Should be called twice: once for CREATE TABLE IF NOT EXISTS, once for INSERT
    assert mock_cursor.execute.call_count == 2
    # Commit is called twice: once in _ensure_table, once in put_item
    assert mock_conn.commit.call_count == 2


def test_put_item_missing_fields(pg_store):
    """Test put_item with missing required fields."""
    with pytest.raises(ValueError, match="Item must have 'app' and 'id' fields"):
        pg_store.put_item("ignored_table", {"app": "test_app"})
    
    with pytest.raises(ValueError, match="Item must have 'app' and 'id' fields"):
        pg_store.put_item("ignored_table", {"id": "test_id"})


def test_update_item_simple_set(pg_store, mock_connection):
    """Test update_item with simple SET expression."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchone.return_value = ({"existing_field": "old_value"},)
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.update_item(
            "ignored_table",
            {"app": "test_app", "id": "test_id"},
            "SET #field = :value",
            {":value": "new_value"},
            {"#field": "existing_field"}
        )
    
    assert result is not None
    assert result["existing_field"] == "new_value"
    assert result["app"] == "test_app"
    assert result["id"] == "test_id"


def test_update_item_not_found(pg_store, mock_connection):
    """Test update_item when item doesn't exist."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchone.return_value = None
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.update_item(
            "ignored_table",
            {"app": "test_app", "id": "missing_id"},
            "SET field = :value",
            {":value": "new_value"}
        )
    
    assert result is None


def test_delete_item_success(pg_store, mock_connection):
    """Test successful delete_item."""
    mock_conn, mock_cursor = mock_connection
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.delete_item("ignored_table", {"app": "test_app", "id": "test_id"})
    
    assert result is True
    # Should be called twice: once for CREATE TABLE IF NOT EXISTS, once for DELETE
    assert mock_cursor.execute.call_count == 2
    # Commit is called twice: once in _ensure_table, once in delete_item
    assert mock_conn.commit.call_count == 2


def test_delete_item_missing_key(pg_store):
    """Test delete_item with missing app or id."""
    result = pg_store.delete_item("ignored_table", {"app": "test_app"})
    assert result is False


def test_query_simple_app_equality(pg_store, mock_connection):
    """Test query with simple app equality condition."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchall.return_value = [
        ("test_app", "id1", {"field": "value1"}),
        ("test_app", "id2", {"field": "value2"}),
    ]
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.query(
            "ignored_table",
            "app = :app",
            {":app": "test_app"}
        )
    
    assert len(result) == 2
    assert result[0]["app"] == "test_app"
    assert result[0]["id"] == "id1"
    assert result[0]["field"] == "value1"
    assert result[1]["app"] == "test_app"
    assert result[1]["id"] == "id2"


def test_query_with_limit(pg_store, mock_connection):
    """Test query with limit."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchall.return_value = [
        ("test_app", "id1", {"field": "value1"}),
    ]
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.query(
            "ignored_table",
            "app = :app",
            {":app": "test_app"},
            limit=1
        )
    
    assert len(result) == 1


def test_query_no_match(pg_store, mock_connection):
    """Test query with no matching items."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchall.return_value = []
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.query(
            "ignored_table",
            "app = :app",
            {":app": "nonexistent_app"}
        )
    
    assert result == []


def test_scan_all_items(pg_store, mock_connection):
    """Test scan returns all items."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchall.return_value = [
        ("app1", "id1", {"field": "value1"}),
        ("app2", "id2", {"field": "value2"}),
    ]
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.scan("ignored_table")
    
    assert len(result) == 2
    assert result[0]["app"] == "app1"
    assert result[1]["app"] == "app2"


def test_scan_with_limit(pg_store, mock_connection):
    """Test scan with limit."""
    mock_conn, mock_cursor = mock_connection
    mock_cursor.fetchall.return_value = [
        ("app1", "id1", {"field": "value1"}),
    ]
    
    with patch.object(pg_store, '_get_connection', return_value=mock_conn):
        result = pg_store.scan("ignored_table", limit=1)
    
    assert len(result) == 1


def test_singleton_pattern(mock_settings):
    """Test that PgStore follows singleton pattern."""
    PgStore._instance = None
    store1 = PgStore()
    store2 = PgStore()
    assert store1 is store2
    PgStore._instance = None


def test_ensure_table_creates_table(pg_store, mock_connection):
    """Test that _ensure_table creates the table if it doesn't exist."""
    mock_conn, mock_cursor = mock_connection
    
    pg_store._ensure_table(mock_conn)
    
    mock_cursor.execute.assert_called_once()
    mock_conn.commit.assert_called_once()
    # Verify CREATE TABLE IF NOT EXISTS was called
    call_args = mock_cursor.execute.call_args[0][0]
    assert "CREATE TABLE IF NOT EXISTS" in call_args
