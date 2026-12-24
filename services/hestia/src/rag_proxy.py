"""Admin-gated proxy for rag-orchestrator endpoints."""

import logging
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx
from auth.dependencies import require_admin, require_admin_strict
from config import settings
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)
router = APIRouter()
_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}


def _headers(request: Request) -> dict[str, str]:
    headers = {}
    if request.headers.get("content-type"):
        headers["content-type"] = request.headers["content-type"]
    headers.update(correlation_headers())
    return headers


async def _proxy_rag(path: str, request: Request) -> Response:
    if not settings.rag_orchestrator_enabled:
        raise HTTPException(
            status_code=503, detail="rag-orchestrator disabled by feature flag"
        )
    url = f"{settings.rag_svc_url.rstrip('/')}/rag/{path}"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=10.0)
        ) as client:
            response = await client.request(
                request.method,
                url,
                params=list(request.query_params.multi_items()),
                headers=_headers(request),
                content=await request.body(),
            )
    except httpx.RequestError as exc:
        logger.exception("rag-orchestrator proxy request failed")
        raise HTTPException(
            status_code=502, detail="rag-orchestrator is unavailable"
        ) from exc
    return Response(
        content=response.content,
        status_code=response.status_code,
        media_type=response.headers.get("content-type"),
        headers={
            key: value
            for key, value in response.headers.items()
            if key.lower() not in _HOP_BY_HOP and key.lower() != "content-length"
        },
    )


@router.api_route(
    "/rag/{path:path}",
    methods=["GET", "HEAD", "OPTIONS"],
    dependencies=[Depends(require_admin)],
    tags=["rag"],
)
async def proxy_rag(path: str, request: Request) -> Response:
    """Proxy read-only rag-orchestrator requests for admins."""
    return await _proxy_rag(path, request)


@router.api_route(
    "/rag/{path:path}",
    methods=["POST", "PUT", "PATCH", "DELETE"],
    dependencies=[Depends(require_admin_strict)],
    tags=["rag"],
)
async def proxy_rag_mutate(path: str, request: Request) -> Response:
    """Proxy destructive rag-orchestrator requests for strictly verified admins."""
    return await _proxy_rag(path, request)


async def test_integration_upstream(integration_id: str) -> dict[str, Any]:
    """Probe the rag-orchestrator upstream for an integration, failing soft.

    Any upstream exception is caught broadly, logged with ``logger.error``
    including the integration id and exception, and returned as a fail-soft
    result instead of raising.
    """
    tested_at = datetime.now(timezone.utc).isoformat()
    if not settings.rag_orchestrator_enabled:
        return {
            "integration_id": integration_id,
            "success": False,
            "message": "rag-orchestrator disabled by feature flag",
            "details": {},
            "tested_at": tested_at,
        }
    url = (
        f"{settings.rag_svc_url.rstrip('/')}/rag/"
        f"integrations/{quote(integration_id, safe='')}/test"
    )
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, headers=correlation_headers())
        success = response.status_code < 400
        message = (
            "Upstream integration test succeeded"
            if success
            else f"Upstream integration test returned {response.status_code}"
        )
        return {
            "integration_id": integration_id,
            "success": success,
            "message": message,
            "details": {"status_code": response.status_code},
            "tested_at": tested_at,
        }
    except Exception as exc:
        logger.error(
            "rag upstream integration test failed for %s: %s", integration_id, exc
        )
        return {
            "integration_id": integration_id,
            "success": False,
            "message": f"Upstream integration test failed: {exc}",
            "details": {"error": str(exc)},
            "tested_at": tested_at,
        }
