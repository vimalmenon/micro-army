"""Clio-backed persistence for workflow step configurations."""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings
from sophia_models import WorkflowStep

logger = logging.getLogger(__name__)

APP_PARTITION = "workflow-steps"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_step(step: dict) -> list[str]:
    errors = []
    if not isinstance(step.get("name"), str) or not step["name"].strip():
        errors.append("name is required")
    if not isinstance(step.get("purpose"), str) or not step["purpose"].strip():
        errors.append("purpose is required")
    outputs = step.get("outputs") if step.get("outputs") is not None else []
    if not isinstance(outputs, list):
        errors.append("outputs must be a list")
    elif any(not isinstance(output, str) or not output.strip() for output in outputs):
        errors.append("outputs entries must be non-empty strings")
    research_only = (
        step.get("research_only") if step.get("research_only") is not None else False
    )
    if not isinstance(research_only, bool):
        errors.append("research_only must be a boolean")
    return errors


def validate_steps(steps: list[dict]) -> tuple[list[dict], list[dict]]:
    valid_steps = []
    invalid_steps = []
    for step in steps:
        errors = validate_step(step)
        if errors:
            invalid_steps.append({**step, "errors": errors})
        else:
            valid_steps.append(step)
    return valid_steps, invalid_steps


async def _put(item: dict) -> dict:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.error(
            "clio put workflow step returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio put workflow step returned {resp.status_code}")
    return resp.json().get("item", item)


async def create_step(
    name: str,
    purpose: str = "",
    outputs: list[str] | None = None,
    research_only: bool = False,
    order: int = 0,
) -> dict:
    now = _now()
    item = {
        "app": APP_PARTITION,
        "id": uuid.uuid4().hex[:12],
        "name": name,
        "purpose": purpose,
        "outputs": outputs if outputs is not None else [],
        "research_only": research_only,
        "order": order,
        "created_at": now,
        "updated_at": now,
    }
    errors = validate_step(item)
    if errors:
        raise ValueError("; ".join(errors))
    WorkflowStep(**item)
    await _put(item)
    return item


async def get_step(step_id: str) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            url,
            params={"id": step_id},
            headers=correlation_headers(),
        )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.error(
            "clio get workflow step returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio get workflow step returned {resp.status_code}")
    return resp.json().get("item")


async def list_steps() -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_values": {":app_val": APP_PARTITION},
                "expression_attr_names": {"#app": "app"},
                "limit": 200,
            },
            headers=correlation_headers(),
        )
    if resp.status_code != 200:
        logger.error(
            "clio scan workflow steps returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio scan workflow steps returned {resp.status_code}")
    items = resp.json().get("items", [])
    items.sort(key=lambda item: (item.get("order", 0), item.get("name", "")))
    return items


async def update_step(step_id: str, **fields) -> dict:
    item = await get_step(step_id)
    if item is None:
        raise UpstreamError(f"workflow step {step_id} not found")
    item.update(fields)
    item["updated_at"] = _now()
    errors = validate_step(item)
    if errors:
        raise ValueError("; ".join(errors))
    WorkflowStep(**item)
    await _put(item)
    return item


async def delete_step(step_id: str) -> bool:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.delete(
            url,
            params={"id": step_id},
            headers=correlation_headers(),
        )
    if resp.status_code == 404:
        return False
    if resp.status_code != 200:
        logger.error(
            "clio delete workflow step returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio delete workflow step returned {resp.status_code}")
    return True
