"""FastAPI dependency injection for Cognito-protected routes."""

from __future__ import annotations

import logging

from auth.cognito import CognitoClaims, verifier
from config import settings
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer(
    description="AWS Cognito ID token (JWT)",
    auto_error=False,
)


async def require_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CognitoClaims | None:
    """Require a valid Cognito token.

    When Cognito is *not configured* (env vars empty), this dependency accepts
    unauthenticated requests and returns ``None`` — letting you develop locally
    without a Cognito pool.

    When Cognito IS configured, it requires a valid Bearer token and raises
    401 on missing / invalid tokens.
    """
    if not settings.cognito_user_pool_id or not settings.cognito_app_client_id:
        return None  # Auth not configured — open access

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return await verifier.verify(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


async def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CognitoClaims | None:
    """Require a valid Cognito token whose user is in the admin group.

    Same dev-mode escape hatch as ``require_user`` (returns ``None`` when
    Cognito is unconfigured). When configured, requires a valid token AND
    admin-group membership: 401 for missing/invalid tokens, 403 for an
    authenticated user who is not in the admin group.
    """
    if not settings.cognito_user_pool_id or not settings.cognito_app_client_id:
        return None  # Auth not configured — open access

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = await verifier.verify(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    admin_group = settings.cognito_admin_group_name
    if admin_group and admin_group not in claims.cognito_groups:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Admin access required (group '{admin_group}')",
        )

    return claims


async def require_admin_or_internal(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CognitoClaims | None:
    """Accept the configured internal API key or fall back to Cognito admin auth."""
    if settings.api_key and x_api_key == settings.api_key:
        return None
    return await require_admin(credentials)


async def optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CognitoClaims | None:
    """Return claims if a valid token is present, ``None`` otherwise.

    Never raises 401 — used on routes where auth is optional.
    """
    if credentials is None:
        return None
    try:
        return await verifier.verify(credentials.credentials)
    except ValueError:
        return None


async def require_internal(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    """Require the configured internal API key (service-to-service)."""
    if not settings.api_key or x_api_key != settings.api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or missing internal API key",
        )


async def require_admin_strict(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CognitoClaims:
    """Return CognitoClaims for an authenticated admin.

    Unlike ``require_admin``, which returns ``None`` when Cognito is
    unconfigured (the dev-mode auth bypass), this dependency fails closed with
    HTTP 401 when the dev-mode auth bypass is active. When Cognito is
    configured, it delegates to ``require_admin``: missing or invalid
    credentials raise HTTP 401, and non-admin claims raise HTTP 403.
    """
    if not settings.cognito_user_pool_id or not settings.cognito_app_client_id:
        logger.warning("require_admin_strict denied access: dev auth bypass is active")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                "Not authenticated: Admin user management requires Cognito "
                "configuration; dev auth bypass is not permitted"
            ),
            headers={"WWW-Authenticate": "Bearer"},
        )

    claims = await require_admin(credentials)
    if claims is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return claims
