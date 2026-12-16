"""Admin endpoints for integration settings."""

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
