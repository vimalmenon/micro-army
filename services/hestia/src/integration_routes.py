"""Admin endpoints for integration settings."""

import logging
from datetime import datetime, timezone
from typing import Any

from athena_client import UpstreamError
from auth.cognito import CognitoClaims
from auth.dependencies import require_admin
from fastapi import APIRouter, Depends, HTTPException
from integration_models import (
    IntegrationListResponse,
    IntegrationResponse,
    IntegrationTestResponse,
    IntegrationUpdateRequest,
)
from integration_store import (
    list_integrations,
    set_integration_enabled,
    test_integration,
)
from rag_proxy import test_integration_upstream

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["integrations"])


@router.get(
    "/integrations",
    response_model=IntegrationListResponse,
    dependencies=[Depends(require_admin)],
)
async def list_integrations_endpoint():
    try:
        records = await list_integrations()
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return IntegrationListResponse(
        items=[IntegrationResponse(**item) for item in records]
    )


@router.patch("/integrations/{integration_id}", response_model=IntegrationResponse)
async def set_integration_enabled_endpoint(
    integration_id: str,
    body: IntegrationUpdateRequest,
    claims: CognitoClaims | None = Depends(require_admin),
):
    actor = (claims.email or claims.username if claims else None) or "admin"
    try:
        record = await set_integration_enabled(
            integration_id, body.enabled, actor=actor
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return IntegrationResponse(**record)


@router.post(
    "/integrations/{integration_id}/test",
    response_model=IntegrationTestResponse,
    dependencies=[Depends(require_admin)],
)
async def test_integration_endpoint(integration_id: str):
    try:
        result = await test_integration(integration_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return IntegrationTestResponse(**result)


@router.post(
    "/integrations/{integration_id}/test-upstream",
    tags=["integrations"],
    dependencies=[Depends(require_admin)],
)
async def test_integration_upstream_endpoint(integration_id: str) -> dict[str, Any]:
    """Test an integration against the rag-orchestrator upstream, failing soft."""
    tested_at = datetime.now(timezone.utc).isoformat()
    try:
        return await test_integration_upstream(integration_id)
    except Exception as exc:  # noqa: BLE001 - fail soft for admin test endpoint
        logger.error("integration upstream test failed for %s: %s", integration_id, exc)
        return {
            "integration_id": integration_id,
            "success": False,
            "message": f"Upstream integration test failed: {exc}",
            "details": {"error": str(exc)},
            "tested_at": tested_at,
        }
