"""Pass-through proxy for registered upstreams."""

import logging

import httpx
from fastapi import HTTPException, Request, Response

from registry import Upstream

logger = logging.getLogger(__name__)

# Headers that must not be forwarded upstream.
_HOP_BY_HOP = {"host", "content-length", "connection", "authorization", "cookie"}


async def proxy(upstream: Upstream, request: Request) -> Response:
    """Forward a request to the upstream and return its response verbatim."""
    path = request.path_params.get("path", "")
    url = f"{upstream.base_url.rstrip('/')}/{path.lstrip('/')}"
    if request.url.query:
        url += f"?{request.url.query}"

    fwd_headers = {
        k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP
    }
    body = await request.body()

    try:
        async with httpx.AsyncClient(timeout=upstream.timeout) as client:
            resp = await client.request(request.method, url, headers=fwd_headers, content=body or None)
    except httpx.TimeoutException:
        logger.warning("upstream '%s' timed out: %s", upstream.name, url)
        raise HTTPException(status_code=502, detail=f"upstream '{upstream.name}' timed out")
    except httpx.RequestError as exc:
        logger.warning("upstream '%s' unreachable: %s", upstream.name, exc)
        raise HTTPException(status_code=502, detail=f"upstream '{upstream.name}' unreachable")

    # Strip hop-by-hop headers from the response too.
    resp_headers = {
        k: v
        for k, v in resp.headers.items()
        if k.lower() not in ("content-length", "connection", "transfer-encoding")
    }
    return Response(content=resp.content, status_code=resp.status_code, headers=resp_headers)
