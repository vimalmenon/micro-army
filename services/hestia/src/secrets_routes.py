"""Admin-gated secrets browse router (read-only metadata)."""

import asyncio
from typing import Any

from auth.dependencies import require_admin
from fastapi import APIRouter, Depends, Query
from secrets_browser import list_api_keys, list_secrets_browser

router = APIRouter(
    prefix="/api/v1", tags=["secrets"], dependencies=[Depends(require_admin)]
)


@router.get("/secrets")
async def secrets_browser() -> dict[str, Any]:
    """List Infisical secrets with masked values + usage metadata (read-only)."""
    return await asyncio.to_thread(list_secrets_browser)


@router.get("/api-keys")
async def api_keys_browser(
    provider: str | None = Query(
        None,
        description="Filter by provider (deepseek, alibaba)",
    )
) -> dict[str, Any]:
    """List Infisical API keys with metadata, optionally filtered by provider."""
    return await asyncio.to_thread(list_api_keys, provider)
