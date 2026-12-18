"""Correlation-ID propagation for inbound and outbound service calls."""

from __future__ import annotations

import contextvars
import uuid
from collections.abc import Mapping
from typing import Any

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


def _header_from_scope(scope: dict[str, Any], name: str) -> str | None:
    """Read a (case-insensitive) header value from an ASGI scope."""
    target = name.lower().encode("latin-1")
    for key, value in scope.get("headers", []):
        if key == target:
            return value.decode("latin-1")
    return None


class CorrelationIdMiddleware:
    """Set, propagate, and echo a request correlation ID.

    Implemented as a pure ASGI middleware (not ``BaseHTTPMiddleware``) so that
    streaming responses (e.g. Sophia's upstream proxy) are not buffered and
    broken by Starlette's task-group wrapping.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        correlation_id = (
            _header_from_scope(scope, CORRELATION_ID_HEADER)
            or _header_from_scope(scope, REQUEST_ID_HEADER)
            or uuid.uuid4().hex
        )

        token = _correlation_id.set(correlation_id)

        async def send_with_correlation(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                header_keys = (
                    CORRELATION_ID_HEADER.lower().encode("latin-1"),
                    REQUEST_ID_HEADER.lower().encode("latin-1"),
                )
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in header_keys
                ]
                header_value = correlation_id.encode("latin-1")
                headers.extend((key, header_value) for key in header_keys)
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_correlation)
        finally:
            _correlation_id.reset(token)
