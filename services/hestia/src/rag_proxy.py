"""Admin-gated proxy for rag-orchestrator endpoints."""

import logging

import httpx
from auth.dependencies import require_admin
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


@router.api_route(
    "/rag/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    dependencies=[Depends(require_admin)],
    tags=["rag"],
)
async def proxy_rag(path: str, request: Request):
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
