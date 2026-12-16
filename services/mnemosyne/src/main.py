import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from config import settings
from db import get_connection, init_db, table_counts, wal_mode
from fastapi import FastAPI
from models import HealthResponse, TableCounts

from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("mnemosyne")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("Starting mnemosyne...")
    init_db()
    yield
    logger.info("Shutting down mnemosyne...")


app = FastAPI(
    title="mnemosyne",
    description="NFS-backed issue store (SQLite) microservice",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    conn = get_connection()
    try:
        return HealthResponse(
            service="mnemosyne",
            status="ok",
            sqlite_path=settings.db_path,
            wal_mode=wal_mode(conn),
            counts=TableCounts(**table_counts(conn)),
        )
    finally:
        conn.close()
