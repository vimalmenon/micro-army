"""Dual-write KV store wrapper for clio backend migration (COM-28).

During the migration from DynamoDB to PostgreSQL, this wrapper writes to both
backends and reads from the primary backend. This ensures data consistency and
allows for a safe cutover.
"""

import logging
from typing import Any

from config import settings
from dynamo_client import DynamoClient
from pg_store import PgStore

logger = logging.getLogger(__name__)


class DualWriteStore:
    """Wrapper that writes to both DynamoDB and PostgreSQL during migration.
    
    Reads come from the primary backend (configured via store_backend).
    Writes go to both backends to keep them in sync.
    """
    
    def __init__(self, primary: str = "dynamo"):
        """Initialize dual-write store.
        
        Args:
            primary: Which backend to read from ("dynamo" or "postgres")
        """
        self.primary = primary.lower()
        self.dynamo = DynamoClient()
        self.postgres = PgStore()
        logger.info(
            "DualWriteStore initialized: primary=%s, writing to both backends",
            self.primary
        )
    
    def _get_primary_store(self):
        """Return the primary store for reads."""
        return self.dynamo if self.primary == "dynamo" else self.postgres
    
    def _get_secondary_store(self):
        """Return the secondary store for dual-writes."""
        return self.postgres if self.primary == "dynamo" else self.dynamo
    
    def get_item(self, table_name: str, key: dict[str, Any]) -> dict[str, Any] | None:
        """Get item from primary backend."""
        return self._get_primary_store().get_item(table_name, key)
    
    def put_item(self, table_name: str, item: dict[str, Any]) -> dict[str, Any]:
        """Put item to both backends."""
        # Write to primary first
        result = self._get_primary_store().put_item(table_name, item)
        
        # Write to secondary (best-effort, log errors but don't fail)
        try:
            self._get_secondary_store().put_item(table_name, item)
        except Exception as e:
            logger.error(
                "Dual-write to secondary backend failed (primary=%s): %s",
                self.primary,
                e
            )
        
        return result
    
    def update_item(
        self,
        table_name: str,
        key: dict[str, Any],
        update_expression: str,
        expression_attr_values: dict[str, Any],
        expression_attr_names: dict[str, str] | None = None,
        return_values: str = "ALL_NEW",
        condition_expression: str | None = None,
    ) -> dict[str, Any] | None:
        """Update item in both backends."""
        # Update primary first
        result = self._get_primary_store().update_item(
            table_name,
            key,
            update_expression,
            expression_attr_values,
            expression_attr_names,
            return_values,
            condition_expression,
        )
        
        # Update secondary (best-effort)
        try:
            self._get_secondary_store().update_item(
                table_name,
                key,
                update_expression,
                expression_attr_values,
                expression_attr_names,
                return_values,
                condition_expression,
            )
        except Exception as e:
            logger.error(
                "Dual-write update to secondary backend failed (primary=%s): %s",
                self.primary,
                e
            )
        
        return result
    
    def delete_item(self, table_name: str, key: dict[str, Any]) -> bool:
        """Delete item from both backends."""
        # Delete from primary first
        result = self._get_primary_store().delete_item(table_name, key)
        
        # Delete from secondary (best-effort)
        try:
            self._get_secondary_store().delete_item(table_name, key)
        except Exception as e:
            logger.error(
                "Dual-write delete to secondary backend failed (primary=%s): %s",
                self.primary,
                e
            )
        
        return result
    
    def query(
        self,
        table_name: str,
        key_condition_expression: str,
        expression_attr_values: dict[str, Any],
        expression_attr_names: dict[str, str] | None = None,
        filter_expression: str | None = None,
        index_name: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Query from primary backend."""
        return self._get_primary_store().query(
            table_name,
            key_condition_expression,
            expression_attr_values,
            expression_attr_names,
            filter_expression,
            index_name,
            limit,
        )
    
    def scan(
        self,
        table_name: str,
        filter_expression: str | None = None,
        expression_attr_values: dict[str, Any] | None = None,
        expression_attr_names: dict[str, str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Scan from primary backend."""
        return self._get_primary_store().scan(
            table_name,
            filter_expression,
            expression_attr_values,
            expression_attr_names,
            limit,
        )
