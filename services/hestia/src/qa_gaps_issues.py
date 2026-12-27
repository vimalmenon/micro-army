"""QA Gap tracking using the existing issues table with labels (COM-19).

QA gaps are stored as issues in Mnemosyne with labels:
- type:qa-gap (identifies this as a QA gap)
- gap:<category> (e.g., gap:api-contract, gap:information-architecture, gap:authentication, gap:epic-level)

This allows reusing the existing issue infrastructure while providing a
dedicated API for QA gap management.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal

import httpx
from config import settings
from fastapi import HTTPException
from pydantic import BaseModel, Field
from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

# QA gap categories (from qa-gap-analysis.md)
QA_GAP_CATEGORIES = [
    "api-contract",
    "information-architecture",
    "authentication",
    "epic-level",
]

QA_GAP_TYPE_LABEL = "type:qa-gap"

GapCategory = Literal[
    "api-contract",
    "information-architecture",
    "authentication",
    "epic-level",
]
GapSeverity = Literal["low", "medium", "high", "critical"]
GapStatus = Literal["open", "in-progress", "resolved", "wont-fix"]


def _mnemosyne_headers() -> dict[str, str]:
    return correlation_headers(
        {
            "X-API-Key": settings.mnemosyne_api_key,
            "Content-Type": "application/json",
        }
    )


def _mnemosyne_url(path: str) -> str:
    return f"{settings.mnemosyne_svc_url.rstrip('/')}{path}"


class QAGapCreateRequest(BaseModel):
    """Request to create a new QA gap."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str = ""
    category: GapCategory = Field(..., description="Gap category")
    severity: GapSeverity = Field(default="medium")
    discovered_in_story: str | None = Field(None, description="Story identifier where gap was discovered")
    prevention_procedure: str = Field("", description="Steps to prevent this gap in future")


class QAGapUpdateRequest(BaseModel):
    """Request to update a QA gap."""

    title: str | None = None
    description: str | None = None
    category: GapCategory | None = None
    severity: GapSeverity | None = None
    status: GapStatus | None = None
    prevention_procedure: str | None = None
    resolved_in_story: str | None = None


class QAGapResponse(BaseModel):
    """QA gap response model."""

    identifier: str
    title: str
    description: str
    category: str
    severity: str
    status: str
    discovered_in_story: str | None = None
    prevention_procedure: str = ""
    resolved_in_story: str | None = None
    created_at: str | None = None
    created_by: str | None = None
    updated_at: str | None = None


class QAGapListResponse(BaseModel):
    """List of QA gaps."""

    items: list[QAGapResponse]
    total: int


def _extract_category_from_labels(labels: list[str]) -> str | None:
    """Extract the gap category from labels (e.g., 'gap:api-contract' -> 'api-contract')."""
    for label in labels:
        if label.startswith("gap:"):
            return label[4:]
    return None


def _extract_metadata_from_description(description: str) -> dict[str, Any]:
    """Extract structured metadata from description JSON block."""
    match = re.search(r'<!--\s*QA_GAP_METADATA\s*(\{.*?\})\s*-->', description, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass
    return {}


def _build_description_with_metadata(
    base_description: str,
    category: str,
    severity: str,
    discovered_in_story: str | None,
    prevention_procedure: str,
    resolved_in_story: str | None = None,
) -> str:
    """Build description with embedded metadata."""
    metadata = {
        "category": category,
        "severity": severity,
        "discovered_in_story": discovered_in_story,
        "prevention_procedure": prevention_procedure,
        "resolved_in_story": resolved_in_story,
    }

    metadata_json = json.dumps(metadata, indent=2)
    return f"{base_description}\n\n<!-- QA_GAP_METADATA\n{metadata_json}\n-->"


def _issue_to_qa_gap(issue: dict) -> QAGapResponse:
    """Convert an issue dict to a QAGapResponse."""
    labels = issue.get("labels", [])
    category = _extract_category_from_labels(labels) or "unknown"
    description = issue.get("description", "")
    metadata = _extract_metadata_from_description(description)

    # Extract the clean description (without metadata block)
    clean_description = re.sub(
        r'<!--\s*QA_GAP_METADATA.*?-->',
        '',
        description,
        flags=re.DOTALL
    ).strip()

    # Map issue state to gap status
    state = issue.get("state", "Backlog").lower()
    status_map = {
        "backlog": "open",
        "todo": "open",
        "in progress": "in-progress",
        "in_review": "in-progress",
        "done": "resolved",
        "canceled": "wont-fix",
        "cancelled": "wont-fix",
    }
    status = status_map.get(state, "open")

    return QAGapResponse(
        identifier=issue.get("identifier", ""),
        title=issue.get("title", "").replace("[QA Gap] ", ""),
        description=clean_description,
        category=category,
        severity=metadata.get("severity", "medium"),
        status=status,
        discovered_in_story=metadata.get("discovered_in_story"),
        prevention_procedure=metadata.get("prevention_procedure", ""),
        resolved_in_story=metadata.get("resolved_in_story"),
        created_at=issue.get("created_at"),
        created_by=issue.get("created_by"),
        updated_at=issue.get("updated_at"),
    )


def _severity_to_priority(severity: str) -> int:
    """Convert severity to Linear priority (0=None, 1=Urgent, 2=High, 3=Medium, 4=Low)."""
    mapping = {
        "critical": 1,
        "high": 2,
        "medium": 3,
        "low": 4,
    }
    return mapping.get(severity, 3)


async def create_qa_gap(body: QAGapCreateRequest) -> QAGapResponse:
    """Create a new QA gap as an issue with labels."""
    if not settings.mnemosyne_api_key:
        raise HTTPException(status_code=503, detail="Mnemosyne not configured")

    if body.category not in QA_GAP_CATEGORIES:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid category. Must be one of: {', '.join(QA_GAP_CATEGORIES)}"
        )

    full_description = _build_description_with_metadata(
        base_description=body.description,
        category=body.category,
        severity=body.severity,
        discovered_in_story=body.discovered_in_story,
        prevention_procedure=body.prevention_procedure,
    )

    labels = [
        QA_GAP_TYPE_LABEL,
        f"gap:{body.category}",
    ]

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                _mnemosyne_url("/api/v1/issues"),
                headers=_mnemosyne_headers(),
                json={
                    "title": f"[QA Gap] {body.title}",
                    "description": full_description,
                    "priority": _severity_to_priority(body.severity),
                    "labels": labels,
                },
            )

            if not 200 <= resp.status_code < 300:
                logger.error("Failed to create QA gap: %s %s", resp.status_code, resp.text)
                raise HTTPException(
                    status_code=resp.status_code,
                    detail=f"Failed to create QA gap: {resp.text}"
                )

            result = resp.json()
            identifier = result.get("identifier")

            # Fetch the created issue to return full details
            get_resp = await client.get(
                _mnemosyne_url(f"/api/v1/issues/{identifier}"),
                headers=_mnemosyne_headers(),
            )

            if not 200 <= get_resp.status_code < 300:
                raise HTTPException(
                    status_code=get_resp.status_code,
                    detail=f"Failed to fetch created QA gap: {get_resp.text}"
                )

            issue = get_resp.json()
            return _issue_to_qa_gap(issue)

    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Mnemosyne request timed out")
    except httpx.TransportError as exc:
        raise HTTPException(status_code=502, detail=f"Mnemosyne transport error: {exc}")


async def list_qa_gaps(
    category: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> QAGapListResponse:
    """List QA gaps with optional filters."""
    if not settings.mnemosyne_api_key:
        raise HTTPException(status_code=503, detail="Mnemosyne not configured")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                _mnemosyne_url("/api/v1/issues"),
                headers=_mnemosyne_headers(),
                params={
                    "label": QA_GAP_TYPE_LABEL,
                    "limit": limit,
                    "offset": offset,
                },
            )

            if not 200 <= resp.status_code < 300:
                logger.error("Failed to list QA gaps: %s %s", resp.status_code, resp.text)
                raise HTTPException(
                    status_code=resp.status_code,
                    detail=f"Failed to list QA gaps: {resp.text}"
                )

            data = resp.json()
            items = data.get("items", [])

            # Convert to QA gap responses
            qa_gaps = [_issue_to_qa_gap(issue) for issue in items]

            # Apply filters
            if category:
                qa_gaps = [gap for gap in qa_gaps if gap.category == category]
            if severity:
                qa_gaps = [gap for gap in qa_gaps if gap.severity == severity]
            if status:
                qa_gaps = [gap for gap in qa_gaps if gap.status == status]

            return QAGapListResponse(
                items=qa_gaps,
                total=len(qa_gaps),
            )

    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Mnemosyne request timed out")
    except httpx.TransportError as exc:
        raise HTTPException(status_code=502, detail=f"Mnemosyne transport error: {exc}")


async def get_qa_gap(identifier: str) -> QAGapResponse:
    """Get a specific QA gap by identifier."""
    if not settings.mnemosyne_api_key:
        raise HTTPException(status_code=503, detail="Mnemosyne not configured")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                _mnemosyne_url(f"/api/v1/issues/{identifier}"),
                headers=_mnemosyne_headers(),
            )

            if resp.status_code == 404:
                raise HTTPException(status_code=404, detail=f"QA gap {identifier} not found")

            if not 200 <= resp.status_code < 300:
                logger.error("Failed to get QA gap: %s %s", resp.status_code, resp.text)
                raise HTTPException(
                    status_code=resp.status_code,
                    detail=f"Failed to get QA gap: {resp.text}"
                )

            issue = resp.json()

            # Verify this is actually a QA gap
            labels = issue.get("labels", [])
            if QA_GAP_TYPE_LABEL not in labels:
                raise HTTPException(
                    status_code=404,
                    detail=f"Issue {identifier} is not a QA gap"
                )

            return _issue_to_qa_gap(issue)

    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Mnemosyne request timed out")
    except httpx.TransportError as exc:
        raise HTTPException(status_code=502, detail=f"Mnemosyne transport error: {exc}")


async def update_qa_gap(identifier: str, body: QAGapUpdateRequest) -> QAGapResponse:
    """Update a QA gap."""
    if not settings.mnemosyne_api_key:
        raise HTTPException(status_code=503, detail="Mnemosyne not configured")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            # First, fetch the existing issue
            get_resp = await client.get(
                _mnemosyne_url(f"/api/v1/issues/{identifier}"),
                headers=_mnemosyne_headers(),
            )

            if get_resp.status_code == 404:
                raise HTTPException(status_code=404, detail=f"QA gap {identifier} not found")

            if not 200 <= get_resp.status_code < 300:
                raise HTTPException(
                    status_code=get_resp.status_code,
                    detail=f"Failed to fetch QA gap: {get_resp.text}"
                )

            issue = get_resp.json()

            # Verify this is actually a QA gap
            labels = issue.get("labels", [])
            if QA_GAP_TYPE_LABEL not in labels:
                raise HTTPException(
                    status_code=404,
                    detail=f"Issue {identifier} is not a QA gap"
                )

            # Build update payload
            update_payload: dict[str, Any] = {}

            if body.title is not None:
                update_payload["title"] = f"[QA Gap] {body.title}"

            if body.description is not None or body.category is not None or body.severity is not None or body.prevention_procedure is not None or body.resolved_in_story is not None:
                # Need to rebuild description with metadata
                current_metadata = _extract_metadata_from_description(issue.get("description", ""))

                # Extract clean description
                clean_description = re.sub(
                    r'<!--\s*QA_GAP_METADATA.*?-->',
                    '',
                    issue.get("description", ""),
                    flags=re.DOTALL
                ).strip()

                # Use new values or keep existing
                new_category = body.category or current_metadata.get("category", "unknown")
                new_severity = body.severity or current_metadata.get("severity", "medium")
                new_discovered = body.discovered_in_story if body.discovered_in_story is not None else current_metadata.get("discovered_in_story")
                new_prevention = body.prevention_procedure if body.prevention_procedure is not None else current_metadata.get("prevention_procedure", "")
                new_resolved = body.resolved_in_story if body.resolved_in_story is not None else current_metadata.get("resolved_in_story")

                new_description = body.description if body.description is not None else clean_description

                update_payload["description"] = _build_description_with_metadata(
                    base_description=new_description,
                    category=new_category,
                    severity=new_severity,
                    discovered_in_story=new_discovered,
                    prevention_procedure=new_prevention,
                    resolved_in_story=new_resolved,
                )

                # Update category label if changed
                if body.category and body.category != current_metadata.get("category"):
                    # Remove old category label
                    old_category = current_metadata.get("category")
                    if old_category:
                        await client.delete(
                            _mnemosyne_url(f"/api/v1/issues/{identifier}/labels/gap:{old_category}"),
                            headers=_mnemosyne_headers(),
                        )
                    # Add new category label
                    await client.post(
                        _mnemosyne_url(f"/api/v1/issues/{identifier}/labels"),
                        headers=_mnemosyne_headers(),
                        json={"label": f"gap:{body.category}"},
                    )

            # Update priority if severity changed
            if body.severity:
                update_payload["priority"] = _severity_to_priority(body.severity)

            # Update state if status changed
            if body.status:
                state_map = {
                    "open": "Backlog",
                    "in-progress": "In Progress",
                    "resolved": "Done",
                    "wont-fix": "Canceled",
                }
                update_payload["state"] = state_map.get(body.status, "Backlog")

            # Apply updates
            if update_payload:
                patch_resp = await client.patch(
                    _mnemosyne_url(f"/api/v1/issues/{identifier}"),
                    headers=_mnemosyne_headers(),
                    json=update_payload,
                )

                if not 200 <= patch_resp.status_code < 300:
                    logger.error("Failed to update QA gap: %s %s", patch_resp.status_code, patch_resp.text)
                    raise HTTPException(
                        status_code=patch_resp.status_code,
                        detail=f"Failed to update QA gap: {patch_resp.text}"
                    )

            # Fetch updated issue
            final_resp = await client.get(
                _mnemosyne_url(f"/api/v1/issues/{identifier}"),
                headers=_mnemosyne_headers(),
            )

            if not 200 <= final_resp.status_code < 300:
                raise HTTPException(
                    status_code=final_resp.status_code,
                    detail=f"Failed to fetch updated QA gap: {final_resp.text}"
                )

            return _issue_to_qa_gap(final_resp.json())

    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Mnemosyne request timed out")
    except httpx.TransportError as exc:
        raise HTTPException(status_code=502, detail=f"Mnemosyne transport error: {exc}")


async def delete_qa_gap(identifier: str) -> None:
    """Delete a QA gap."""
    if not settings.mnemosyne_api_key:
        raise HTTPException(status_code=503, detail="Mnemosyne not configured")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            # First, verify this is a QA gap
            get_resp = await client.get(
                _mnemosyne_url(f"/api/v1/issues/{identifier}"),
                headers=_mnemosyne_headers(),
            )

            if get_resp.status_code == 404:
                raise HTTPException(status_code=404, detail=f"QA gap {identifier} not found")

            if not 200 <= get_resp.status_code < 300:
                raise HTTPException(
                    status_code=get_resp.status_code,
                    detail=f"Failed to fetch QA gap: {get_resp.text}"
                )

            issue = get_resp.json()
            labels = issue.get("labels", [])
            if QA_GAP_TYPE_LABEL not in labels:
                raise HTTPException(
                    status_code=404,
                    detail=f"Issue {identifier} is not a QA gap"
                )

            # Delete the issue
            del_resp = await client.delete(
                _mnemosyne_url(f"/api/v1/issues/{identifier}"),
                headers=_mnemosyne_headers(),
            )

            if not 200 <= del_resp.status_code < 300:
                logger.error("Failed to delete QA gap: %s %s", del_resp.status_code, del_resp.text)
                raise HTTPException(
                    status_code=del_resp.status_code,
                    detail=f"Failed to delete QA gap: {del_resp.text}"
                )

    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="Mnemosyne request timed out")
    except httpx.TransportError as exc:
        raise HTTPException(status_code=502, detail=f"Mnemosyne transport error: {exc}")


def get_qa_gap_categories() -> list[str]:
    """List available QA gap categories."""
    return QA_GAP_CATEGORIES
