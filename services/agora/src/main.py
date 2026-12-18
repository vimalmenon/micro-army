"""Agora — one authenticated gateway in front of every upstream API."""

import logging
from contextlib import asynccontextmanager

from auth.dependencies import require_user
from config import settings
from fastapi import Depends, FastAPI, HTTPException, Request
from models import agora_health_payload
from proxy import proxy
from registry import load_upstreams

from shared.correlation import CorrelationIdMiddleware
from shared.health import HealthResponse
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("agora")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.registry = load_upstreams(settings.upstreams_path)
    logger.info(
        "Agora started with %d upstream(s): %s",
        len(app.state.registry),
        ", ".join(sorted(app.state.registry)) or "none",
    )
    yield
    logger.info("Shutting down agora...")


app = FastAPI(
    title="agora",
    description="One authenticated gateway in front of every upstream API",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


def build_health_response() -> HealthResponse:
    """Build Agora's shared health payload."""
    return agora_health_payload()


@app.get("/health", response_model=HealthResponse, tags=["system"])
@app.get("/v1/health", response_model=HealthResponse, tags=["system"])
async def health():
    return build_health_response()


@app.api_route(
    "/v1/{upstream}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"]
)
async def route(
    upstream: str, path: str, request: Request, _user=Depends(require_user)
):
    """Proxy a request to a registered upstream (JWT-gated)."""
    registry = app.state.registry
    if upstream not in registry:
        raise HTTPException(status_code=404, detail=f"unknown upstream '{upstream}'")
    return await proxy(registry[upstream], request)
