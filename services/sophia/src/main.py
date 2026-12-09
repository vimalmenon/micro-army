"""Temporary compatibility proxy for Sophia's former API."""

import logging
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import Response

from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler
from shared.correlation import CorrelationIdMiddleware, correlation_headers

setup_logging("sophia")
logger = logging.getLogger(__name__)

HESTIA_URL = os.getenv(
    "HESTIA_SVC_URL", "http://hestia.microservices.svc.cluster.local:8000"
).rstrip("/")
_ALLOWED_PATHS = {"ask", "ask-logs", "po", "blog", "script", "anomalies", "docs", "redoc", "openapi.json"}
_HOP_BY_HOP = {
    b"connection", b"keep-alive", b"proxy-authenticate",
    b"proxy-authorization", b"te", b"trailer", b"transfer-encoding", b"upgrade",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=10.0)
    ) as client:
        app.state.hestia_client = client
        yield


app = FastAPI(title="sophia", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


@app.get("/health")
async def health():
    return {"service": "sophia", "status": "healthy"}


def _client(request: Request) -> httpx.AsyncClient:
    return request.app.state.hestia_client


def _forward_headers(headers: httpx.Headers) -> list[tuple[bytes, bytes]]:
    connection_headers = {
        name.strip().encode("ascii").lower()
        for value in headers.get_list("connection")
        for name in value.split(",")
    }
    return [
        (name, value)
        for name, value in headers.raw
        if name.lower() not in _HOP_BY_HOP | connection_headers
    ]


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def forward(path: str, request: Request, client: httpx.AsyncClient = Depends(_client)):
    if path.split("/", 1)[0] not in _ALLOWED_PATHS:
        raise HTTPException(status_code=404, detail="Not Found")

    url = httpx.URL(HESTIA_URL).copy_with(
        raw_path=request.scope["raw_path"], query=request.scope["query_string"]
    )
    try:
        async with client.stream(
            request.method,
            url,
            headers={
                **{
                    name.decode("latin-1"): value.decode("latin-1")
                    for name, value in _forward_headers(httpx.Headers(request.headers.raw))
                },
                **correlation_headers(),
            },
            content=await request.body(),
        ) as upstream:
            body = b"".join([chunk async for chunk in upstream.aiter_raw()])
            response = Response(content=body, status_code=upstream.status_code)
            response.raw_headers = _forward_headers(upstream.headers)
            return response
    except httpx.RequestError as exc:
        logger.exception("Hestia proxy request failed")
        raise HTTPException(status_code=502, detail="Hestia is unavailable") from exc
