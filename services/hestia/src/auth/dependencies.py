"""FastAPI dependency injection for Cognito-protected routes."""

from __future__ import annotations

import logging
from auth.cognito import CognitoClaims, verifier
from config import settings
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger(__name__)

# Dev-mode bypass flag: when Cognito is unconfigured (cognito_user_pool_id or
# cognito_app_client_id unset), require_user/require_admin allow anonymous
# access for local development. require_admin_strict ignores this bypass.
DEV_MODE_BYPASS_ACTIVE = "cognito_user_pool_id/cognito_app_client_id unset"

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

    Dev-mode bypass: when Cognito is unconfigured (``cognito_user_pool_id`` or
    ``cognito_app_client_id`` is empty), this dev-mode escape hatch returns
    ``None`` and **grants admin privileges** to unauthenticated callers so
    local development works without a Cognito pool. Destructive operations
    must use ``require_admin_strict`` instead — it fails closed under the
    dev-mode bypass and never grants admin privileges without Cognito.
    When configured (non-dev mode), behavior is unchanged: requires a valid
    token AND admin-group membership — 401 for missing/invalid tokens, 403
    for an authenticated user who is not in the admin group.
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
    """Require an admin for destructive user/role operations.

    Fail-closed under the dev-mode bypass: when Cognito is unconfigured
    (``cognito_user_pool_id`` or ``cognito_app_client_id`` unset), this
    dependency always denies access with HTTP 403, regardless of any dev-mode
    admin claims. Otherwise it delegates to ``require_admin`` and returns the
    verified admin claims.
    """
    if not settings.cognito_user_pool_id or not settings.cognito_app_client_id:
        logger.warning(
            "require_admin_strict denied: %s (dev-mode bypass active)",
            DEV_MODE_BYPASS_ACTIVE,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin user management requires Cognito configuration (dev-mode bypass active)",
        )

    claims = await require_admin(credentials)
    if claims is not None:
        return claims

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Admin access required",
    )
