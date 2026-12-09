"""Correlation-ID propagation for inbound and outbound service calls."""

from __future__ import annotations

import contextvars
import uuid
from collections.abc import Mapping
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

CORRELATION_ID_HEADER = "X-Correlation-ID"
REQUEST_ID_HEADER = "X-Request-ID"

_correlation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "correlation_id",
    default=None,
)


def get_correlation_id() -> str | None:
    """Return the correlation ID for the current execution context."""
    return _correlation_id.get()


def correlation_headers(
    headers: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Copy headers and add the current correlation ID when available."""
    result = {str(key): str(value) for key, value in (headers or {}).items()}
    correlation_id = get_correlation_id()
    if correlation_id:
        result[CORRELATION_ID_HEADER] = correlation_id
    return result


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Set, propagate, and echo a request correlation ID."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        correlation_id = (
            request.headers.get(CORRELATION_ID_HEADER)
            or request.headers.get(REQUEST_ID_HEADER)
            or uuid.uuid4().hex
        )
        token = _correlation_id.set(correlation_id)
        try:
            response = await call_next(request)
            response.headers[CORRELATION_ID_HEADER] = correlation_id
            return response
        finally:
            _correlation_id.reset(token)
