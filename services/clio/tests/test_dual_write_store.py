"""Tests for dual-write KV store wrapper (COM-28)."""

import pytest
from unittest.mock import MagicMock, patch
from dual_write_store import DualWriteStore


@pytest.fixture
def mock_dynamo():
    """Mock DynamoDB client."""
    with patch("dual_write_store.DynamoClient") as mock:
        instance = MagicMock()
        mock.return_value = instance
        yield instance


@pytest.fixture
def mock_postgres():
    """Mock PostgreSQL store."""
    with patch("dual_write_store.PgStore") as mock:
        instance = MagicMock()
        mock.return_value = instance
        yield instance


@pytest.fixture
def dual_store_dynamo_primary(mock_dynamo, mock_postgres):
    """DualWriteStore with DynamoDB as primary."""
    return DualWriteStore(primary="dynamo")


@pytest.fixture
def dual_store_postgres_primary(mock_dynamo, mock_postgres):
    """DualWriteStore with PostgreSQL as primary."""
    return DualWriteStore(primary="postgres")


class TestDualWriteStoreInit:
    """Test DualWriteStore initialization."""
    
    def test_init_dynamo_primary(self, mock_dynamo, mock_postgres):
        """Test initialization with DynamoDB as primary."""
        store = DualWriteStore(primary="dynamo")
        assert store.primary == "dynamo"
        assert store.dynamo is mock_dynamo
        assert store.postgres is mock_postgres
    
    def test_init_postgres_primary(self, mock_dynamo, mock_postgres):
        """Test initialization with PostgreSQL as primary."""
        store = DualWriteStore(primary="postgres")
        assert store.primary == "postgres"
        assert store.dynamo is mock_dynamo
        assert store.postgres is mock_postgres
    
    def test_init_case_insensitive(self, mock_dynamo, mock_postgres):
        """Test that primary backend is case-insensitive."""
        store = DualWriteStore(primary="DYNAMO")
        assert store.primary == "dynamo"


class TestDualWriteGetItem:
    """Test get_item reads from primary backend."""
    
    def test_get_item_dynamo_primary(self, dual_store_dynamo_primary, mock_dynamo):
        """Test get_item reads from DynamoDB when it's primary."""
        mock_dynamo.get_item.return_value = {"app": "test", "id": "123"}
        
        result = dual_store_dynamo_primary.get_item("table", {"app": "test", "id": "123"})
        
        mock_dynamo.get_item.assert_called_once_with("table", {"app": "test", "id": "123"})
        assert result == {"app": "test", "id": "123"}
    
    def test_get_item_postgres_primary(self, dual_store_postgres_primary, mock_postgres):
        """Test get_item reads from PostgreSQL when it's primary."""
        mock_postgres.get_item.return_value = {"app": "test", "id": "456"}
        
        result = dual_store_postgres_primary.get_item("table", {"app": "test", "id": "456"})
        
        mock_postgres.get_item.assert_called_once_with("table", {"app": "test", "id": "456"})
        assert result == {"app": "test", "id": "456"}


class TestDualWritePutItem:
    """Test put_item writes to both backends."""
    
    def test_put_item_dynamo_primary_writes_both(self, dual_store_dynamo_primary, mock_dynamo, mock_postgres):
        """Test put_item writes to both backends when DynamoDB is primary."""
        item = {"app": "test", "id": "123", "data": "value"}
        mock_dynamo.put_item.return_value = item
        
        result = dual_store_dynamo_primary.put_item("table", item)
        
        mock_dynamo.put_item.assert_called_once_with("table", item)
        mock_postgres.put_item.assert_called_once_with("table", item)
        assert result == item
    
    def test_put_item_postgres_primary_writes_both(self, dual_store_postgres_primary, mock_dynamo, mock_postgres):
        """Test put_item writes to both backends when PostgreSQL is primary."""
        item = {"app": "test", "id": "456", "data": "value"}
        mock_postgres.put_item.return_value = item
        
        result = dual_store_postgres_primary.put_item("table", item)
        
        mock_postgres.put_item.assert_called_once_with("table", item)
        mock_dynamo.put_item.assert_called_once_with("table", item)
        assert result == item
    
    def test_put_item_secondary_failure_logged(self, dual_store_dynamo_primary, mock_dynamo, mock_postgres, caplog):
        """Test that secondary backend failure is logged but doesn't fail the operation."""
        item = {"app": "test", "id": "123"}
        mock_dynamo.put_item.return_value = item
        mock_postgres.put_item.side_effect = Exception("PostgreSQL connection failed")
        
        with caplog.at_level("ERROR"):
            result = dual_store_dynamo_primary.put_item("table", item)
        
        # Primary write should succeed
        assert result == item
        mock_dynamo.put_item.assert_called_once()
        # Secondary failure should be logged
        assert "Dual-write to secondary backend failed" in caplog.text


class TestDualWriteUpdateItem:
    """Test update_item updates both backends."""
    
    def test_update_item_dynamo_primary_updates_both(self, dual_store_dynamo_primary, mock_dynamo, mock_postgres):
        """Test update_item updates both backends when DynamoDB is primary."""
        key = {"app": "test", "id": "123"}
        update_expr = "SET #field = :value"
        expr_values = {":value": "new_value"}
        expr_names = {"#field": "field"}
        
        mock_dynamo.update_item.return_value = {"app": "test", "id": "123", "field": "new_value"}
        
        result = dual_store_dynamo_primary.update_item(
            "table", key, update_expr, expr_values, expr_names
        )
        
        mock_dynamo.update_item.assert_called_once()
        mock_postgres.update_item.assert_called_once()
        assert result is not None
    
    def test_update_item_secondary_failure_logged(self, dual_store_dynamo_primary, mock_dynamo, mock_postgres, caplog):
        """Test that secondary backend update failure is logged."""
        key = {"app": "test", "id": "123"}
        mock_dynamo.update_item.return_value = {"app": "test", "id": "123"}
        mock_postgres.update_item.side_effect = Exception("PostgreSQL update failed")
        
        with caplog.at_level("ERROR"):
            result = dual_store_dynamo_primary.update_item("table", key, "SET x = :v", {":v": "1"})
        
        assert result is not None
        assert "Dual-write update to secondary backend failed" in caplog.text


class TestDualWriteDeleteItem:
    """Test delete_item deletes from both backends."""
    
    def test_delete_item_dynamo_primary_deletes_both(self, dual_store_dynamo_primary, mock_dynamo, mock_postgres):
        """Test delete_item deletes from both backends when DynamoDB is primary."""
        key = {"app": "test", "id": "123"}
        mock_dynamo.delete_item.return_value = True
        
        result = dual_store_dynamo_primary.delete_item("table", key)
        
        mock_dynamo.delete_item.assert_called_once_with("table", key)
        mock_postgres.delete_item.assert_called_once_with("table", key)
        assert result is True
    
    def test_delete_item_secondary_failure_logged(self, dual_store_dynamo_primary, mock_dynamo, mock_postgres, caplog):
        """Test that secondary backend delete failure is logged."""
        key = {"app": "test", "id": "123"}
        mock_dynamo.delete_item.return_value = True
        mock_postgres.delete_item.side_effect = Exception("PostgreSQL delete failed")
        
        with caplog.at_level("ERROR"):
            result = dual_store_dynamo_primary.delete_item("table", key)
        
        assert result is True
        assert "Dual-write delete to secondary backend failed" in caplog.text


class TestDualWriteQuery:
    """Test query reads from primary backend."""
    
    def test_query_dynamo_primary(self, dual_store_dynamo_primary, mock_dynamo):
        """Test query reads from DynamoDB when it's primary."""
        mock_dynamo.query.return_value = [{"app": "test", "id": "1"}]
        
        result = dual_store_dynamo_primary.query(
            "table", "app = :app", {":app": "test"}
        )
        
        mock_dynamo.query.assert_called_once()
        assert len(result) == 1
    
    def test_query_postgres_primary(self, dual_store_postgres_primary, mock_postgres):
        """Test query reads from PostgreSQL when it's primary."""
        mock_postgres.query.return_value = [{"app": "test", "id": "2"}]
        
        result = dual_store_postgres_primary.query(
            "table", "app = :app", {":app": "test"}
        )
        
        mock_postgres.query.assert_called_once()
        assert len(result) == 1


class TestDualWriteScan:
    """Test scan reads from primary backend."""
    
    def test_scan_dynamo_primary(self, dual_store_dynamo_primary, mock_dynamo):
        """Test scan reads from DynamoDB when it's primary."""
        mock_dynamo.scan.return_value = [{"app": "test", "id": "1"}]
        
        result = dual_store_dynamo_primary.scan("table")
        
        mock_dynamo.scan.assert_called_once()
        assert len(result) == 1
    
    def test_scan_postgres_primary(self, dual_store_postgres_primary, mock_postgres):
        """Test scan reads from PostgreSQL when it's primary."""
        mock_postgres.scan.return_value = [{"app": "test", "id": "2"}]
        
        result = dual_store_postgres_primary.scan("table")
        
        mock_postgres.scan.assert_called_once()
        assert len(result) == 1
