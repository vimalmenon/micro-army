"""Postgres connection pool and schema management for Hestia."""

import logging
import os
from contextlib import contextmanager
from typing import Iterator

from config import settings

logger = logging.getLogger(__name__)

_POOL = None


def _get_database_url() -> str:
    """Get the database URL from settings or environment."""
    url = getattr(settings, "database_url", None)
    if not url:
        url = os.getenv("HESTIA_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("Database URL is not configured")
    return url


def _get_pool():
    """Get or create the connection pool."""
    global _POOL
    if _POOL is None:
        from psycopg_pool import ConnectionPool
        
        database_url = _get_database_url()
        _POOL = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=10,
            open=True,
        )
    return _POOL


@contextmanager
def get_connection() -> Iterator:
    """Get a connection from the pool."""
    pool = _get_pool()
    with pool.connection() as conn:
        yield conn


def init_schema(schema_sql: str) -> None:
    """Initialize database schema."""
    with get_connection() as conn:
        conn.execute(schema_sql)


def close_pool() -> None:
    """Close the connection pool."""
    global _POOL
    if _POOL is not None:
        _POOL.close()
        _POOL = None
