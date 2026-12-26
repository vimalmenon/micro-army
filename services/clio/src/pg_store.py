"""PostgreSQL KV store backend for clio, mirroring the DynamoClient interface."""

import logging
from typing import Any

import psycopg2
from psycopg2.extras import Json
from config import settings

logger = logging.getLogger(__name__)


class PgStore:
    """PostgreSQL-backed KV store with the same interface as DynamoClient.
    
    Schema: app TEXT, id TEXT, data JSONB, PRIMARY KEY(app, id)
    """
    
    _instance: "PgStore | None" = None
    
    def __new__(cls) -> "PgStore":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init_client()
        return cls._instance
    
    def _init_client(self) -> None:
        """Initialize PostgreSQL connection parameters."""
        self._conn_kwargs = {
            "host": settings.pg_host,
            "port": settings.pg_port,
            "dbname": settings.pg_dbname,
            "user": settings.pg_user,
            "password": settings.pg_password,
        }
        self._table_name = settings.pg_table_name
        logger.info(
            "PostgreSQL store configured (host=%s, dbname=%s, table=%s)",
            settings.pg_host,
            settings.pg_dbname,
            self._table_name,
        )
    
    def _get_connection(self):
        """Get a new database connection."""
        return psycopg2.connect(**self._conn_kwargs)
    
    def _ensure_table(self, conn) -> None:
        """Ensure the KV table exists."""
        with conn.cursor() as cur:
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table_name} (
                    app TEXT NOT NULL,
                    id TEXT NOT NULL,
                    data JSONB NOT NULL,
                    PRIMARY KEY (app, id)
                )
            """)
        conn.commit()
    
    def get_item(self, table_name: str, key: dict[str, Any]) -> dict[str, Any] | None:
        """Get a single item by key (app, id).
        
        Args:
            table_name: Ignored (uses configured table)
            key: Dict with 'app' and 'id' keys
            
        Returns:
            Item dict with app, id, and all data fields, or None if not found
        """
        try:
            app = key.get("app")
            id_val = key.get("id")
            if not app or not id_val:
                return None
            
            conn = self._get_connection()
            try:
                self._ensure_table(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"SELECT app, id, data FROM {self._table_name} WHERE app = %s AND id = %s",
                        (app, id_val)
                    )
                    row = cur.fetchone()
                    if row:
                        app_val, id_val, data = row
                        # Merge app, id into data for compatibility with DynamoDB format
                        result = {**data, "app": app_val, "id": id_val}
                        return result
                    return None
            finally:
                conn.close()
        except Exception as e:
            logger.error("get_item failed: %s", e)
            raise
    
    def put_item(self, table_name: str, item: dict[str, Any]) -> dict[str, Any]:
        """Put an item into the store.
        
        Args:
            table_name: Ignored (uses configured table)
            item: Dict with 'app', 'id', and other data fields
            
        Returns:
            The item that was stored
        """
        try:
            app = item.get("app")
            id_val = item.get("id")
            if not app or not id_val:
                raise ValueError("Item must have 'app' and 'id' fields")
            
            # Extract data fields (everything except app and id)
            data = {k: v for k, v in item.items() if k not in ("app", "id")}
            
            conn = self._get_connection()
            try:
                self._ensure_table(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        INSERT INTO {self._table_name} (app, id, data)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (app, id) DO UPDATE SET data = EXCLUDED.data
                        """,
                        (app, id_val, Json(data))
                    )
                conn.commit()
                return item
            finally:
                conn.close()
        except Exception as e:
            logger.error("put_item failed: %s", e)
            raise
    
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
        """Update an item.
        
        Note: This is a simplified implementation that supports basic SET operations.
        For complex update expressions, consider using put_item instead.
        
        Args:
            table_name: Ignored (uses configured table)
            key: Dict with 'app' and 'id' keys
            update_expression: DynamoDB-style update expression (e.g., "SET #field = :value")
            expression_attr_values: Values for placeholders in update expression
            expression_attr_names: Names for placeholders (optional)
            return_values: Ignored (always returns ALL_NEW)
            condition_expression: Ignored (not implemented)
            
        Returns:
            Updated item or None if not found
        """
        try:
            app = key.get("app")
            id_val = key.get("id")
            if not app or not id_val:
                return None
            
            # Parse simple SET expressions: "SET #field = :value" or "SET field = :value"
            # This is a simplified parser for common cases
            updates = {}
            if update_expression.startswith("SET "):
                set_clause = update_expression[4:].strip()
                # Split by comma for multiple assignments
                assignments = [a.strip() for a in set_clause.split(",")]
                for assignment in assignments:
                    if "=" in assignment:
                        field_part, value_part = assignment.split("=", 1)
                        field_name = field_part.strip()
                        value_placeholder = value_part.strip()
                        
                        # Resolve field name
                        if expression_attr_names and field_name in expression_attr_names:
                            field_name = expression_attr_names[field_name]
                        
                        # Resolve value
                        if value_placeholder in expression_attr_values:
                            updates[field_name] = expression_attr_values[value_placeholder]
            
            if not updates:
                return self.get_item(table_name, key)
            
            conn = self._get_connection()
            try:
                self._ensure_table(conn)
                with conn.cursor() as cur:
                    # Get current data
                    cur.execute(
                        f"SELECT data FROM {self._table_name} WHERE app = %s AND id = %s",
                        (app, id_val)
                    )
                    row = cur.fetchone()
                    if not row:
                        return None
                    
                    current_data = row[0]
                    # Apply updates
                    current_data.update(updates)
                    
                    # Write back
                    cur.execute(
                        f"UPDATE {self._table_name} SET data = %s WHERE app = %s AND id = %s",
                        (Json(current_data), app, id_val)
                    )
                    conn.commit()
                    
                    # Return updated item
                    result = {**current_data, "app": app, "id": id_val}
                    return result
            finally:
                conn.close()
        except Exception as e:
            logger.error("update_item failed: %s", e)
            raise
    
    def delete_item(self, table_name: str, key: dict[str, Any]) -> bool:
        """Delete an item by key.
        
        Args:
            table_name: Ignored (uses configured table)
            key: Dict with 'app' and 'id' keys
            
        Returns:
            True if deleted
        """
        try:
            app = key.get("app")
            id_val = key.get("id")
            if not app or not id_val:
                return False
            
            conn = self._get_connection()
            try:
                self._ensure_table(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"DELETE FROM {self._table_name} WHERE app = %s AND id = %s",
                        (app, id_val)
                    )
                conn.commit()
                return True
            finally:
                conn.close()
        except Exception as e:
            logger.error("delete_item failed: %s", e)
            raise
    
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
        """Query items by key condition.
        
        Note: This implementation supports simple equality conditions on 'app'.
        
        Args:
            table_name: Ignored (uses configured table)
            key_condition_expression: DynamoDB-style key condition (e.g., "app = :app")
            expression_attr_values: Values for placeholders
            expression_attr_names: Names for placeholders (optional)
            filter_expression: Ignored (not implemented)
            index_name: Ignored (not applicable)
            limit: Maximum number of items to return
            
        Returns:
            List of matching items
        """
        try:
            # Parse simple equality: "app = :app"
            where_clauses = []
            params = []
            
            if "app = :app" in key_condition_expression or "app=:app" in key_condition_expression:
                app_val = expression_attr_values.get(":app")
                if app_val:
                    where_clauses.append("app = %s")
                    params.append(app_val)
            
            if not where_clauses:
                return []
            
            query_sql = f"SELECT app, id, data FROM {self._table_name} WHERE {' AND '.join(where_clauses)}"
            if limit:
                query_sql += f" LIMIT {limit}"
            
            conn = self._get_connection()
            try:
                self._ensure_table(conn)
                with conn.cursor() as cur:
                    cur.execute(query_sql, params)
                    rows = cur.fetchall()
                    
                    items = []
                    for app_val, id_val, data in rows:
                        result = {**data, "app": app_val, "id": id_val}
                        items.append(result)
                    return items
            finally:
                conn.close()
        except Exception as e:
            logger.error("query failed: %s", e)
            raise
    
    def scan(
        self,
        table_name: str,
        filter_expression: str | None = None,
        expression_attr_values: dict[str, Any] | None = None,
        expression_attr_names: dict[str, str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Scan all items in the table.
        
        Args:
            table_name: Ignored (uses configured table)
            filter_expression: Ignored (not implemented)
            expression_attr_values: Ignored
            expression_attr_names: Ignored
            limit: Maximum number of items to return
            
        Returns:
            List of all items
        """
        try:
            query_sql = f"SELECT app, id, data FROM {self._table_name}"
            if limit:
                query_sql += f" LIMIT {limit}"
            
            conn = self._get_connection()
            try:
                self._ensure_table(conn)
                with conn.cursor() as cur:
                    cur.execute(query_sql)
                    rows = cur.fetchall()
                    
                    items = []
                    for app_val, id_val, data in rows:
                        result = {**data, "app": app_val, "id": id_val}
                        items.append(result)
                    return items
            finally:
                conn.close()
        except Exception as e:
            logger.error("scan failed: %s", e)
            raise
