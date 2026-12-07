"""FastAPI dependency injection for Cognito-protected routes."""

from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from auth.cognito import CognitoClaims, verifier
from config import settings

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
