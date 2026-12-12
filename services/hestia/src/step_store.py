"""Clio-backed persistence for workflow step configurations.

COM-731 adds validation for workflow step ordering.
COM-713 adds schema_version + migration.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings
from sophia_models import WorkflowStep

logger = logging.getLogger(__name__)

APP_PARTITION = "workflow-steps"
STEP_SCHEMA_VERSION = 1
_PARAM_TYPES = {"string", "integer", "boolean", "enum"}
_STEP_MIGRATIONS: dict[int, Callable[[dict], dict]] = {}


def _migrate_step(item: dict) -> dict:
    """Upgrade a stored step document to the current schema_version (COM-713).

    Backfills schema_version and applies any registered migrations across schema
    versions. Tolerant of old documents that predate versioning (no schema_version
    key => treated as version 1 baseline). Returns a new dict; does not mutate input.
    """
    if not isinstance(item, dict):
        return item
    migrated = dict(item)
    try:
        version = int(migrated.get("schema_version") or 1)
    except (TypeError, ValueError):
        version = 1
    while version < STEP_SCHEMA_VERSION and version in _STEP_MIGRATIONS:
        migrated = _STEP_MIGRATIONS[version](migrated)
        version += 1
    migrated["schema_version"] = version
    return migrated


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_param(param: dict) -> list[str]:
    errors = []
    name = param.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("param name is required")
    param_type = param.get("type", "string")
    if not isinstance(param_type, str) or param_type not in _PARAM_TYPES:
        errors.append("param type must be one of boolean, enum, integer, string")
    if param_type == "enum":
        enum = param.get("enum")
        if (
            not isinstance(enum, list)
            or not enum
            or any(not isinstance(value, str) or not value for value in enum)
        ):
            errors.append("enum param requires a non-empty list of string values")
    if not isinstance(param.get("required", True), bool):
        errors.append("param required must be a boolean")
    default = param.get("default")
    if default is not None:
        if param_type == "integer" and (
            isinstance(default, bool) or not isinstance(default, int)
        ):
            errors.append("param default must be an integer")
        elif param_type == "boolean" and not isinstance(default, bool):
            errors.append("param default must be a boolean")
        elif param_type == "string" and not isinstance(default, str):
            errors.append("param default must be a string")
        elif param_type == "enum" and (
            not isinstance(default, str)
            or not isinstance(param.get("enum"), list)
            or default not in param["enum"]
        ):
            errors.append("enum param default must be one of the enum values")
    return errors


def validate_rollback_step(step: dict) -> list[str]:
    errors = []
    if not isinstance(step.get("name"), str) or not step["name"].strip():
        errors.append("rollback step name is required")
    if not isinstance(step.get("purpose", ""), str):
        errors.append("rollback purpose must be a string")
    outputs = step.get("outputs") if step.get("outputs") is not None else []
    if not isinstance(outputs, list):
        errors.append("rollback outputs must be a list")
    elif any(not isinstance(output, str) or not output.strip() for output in outputs):
        errors.append("rollback outputs entries must be non-empty strings")
    order = step.get("order", 0)
    if order is None:
        order = 0
    if isinstance(order, bool) or not isinstance(order, int) or order < 0:
        errors.append("rollback order must be a non-negative integer")
    return errors


def validate_rollback_ordering(steps: list[dict]) -> list[str]:
    orders: dict[int, list[str]] = {}
    for step in steps:
        if not isinstance(step, dict) or validate_rollback_step(step):
            continue
        order = step.get("order", 0)
        order = 0 if order is None else int(order)
        orders.setdefault(order, []).append(step.get("name", "<unknown>"))

    return [
        f"duplicate rollback order {order}: {', '.join(sorted(names))}"
        for order, names in sorted(orders.items())
        if len(names) > 1
    ]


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
    order = step.get("order", 0)
    if order is None:
        order = 0
    if isinstance(order, bool) or not isinstance(order, int) or order < 0:
        errors.append("order must be a non-negative integer")

    params = step.get("params") if step.get("params") is not None else []
    if not isinstance(params, list):
        errors.append("params must be a list")
    else:
        for param in params:
            if not isinstance(param, dict):
                errors.append("params entries must be objects")
            else:
                errors.extend(validate_param(param))

    rollback = step.get("rollback") if step.get("rollback") is not None else []
    if not isinstance(rollback, list):
        errors.append("rollback must be a list")
    else:
        for rollback_step in rollback:
            if not isinstance(rollback_step, dict):
                errors.append("rollback entries must be objects")
            else:
                errors.extend(validate_rollback_step(rollback_step))
        errors.extend(validate_rollback_ordering(rollback))

    return errors


def validate_ordering(steps: list[dict]) -> list[str]:
    """Return ordering errors across a set of workflow steps.

    The pipeline runs steps in ``order`` sequence; ambiguous or non-deterministic
    ordering (duplicate ``order`` values among otherwise-valid steps) is flagged
    so misconfigured pipelines are caught before script generation.
    """
    orders: dict[int, list[str]] = {}
    for step in steps:
        if validate_step(step):
            continue
        order = step.get("order", 0)
        order = 0 if order is None else int(order)
        orders.setdefault(order, []).append(step.get("name", "<unknown>"))

    return [
        f"duplicate order {order}: {', '.join(sorted(names))}"
        for order, names in sorted(orders.items())
        if len(names) > 1
    ]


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
    params: list[dict] | None = None,
    rollback: list[dict] | None = None,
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
        "params": params if params is not None else [],
        "rollback": rollback if rollback is not None else [],
        "schema_version": STEP_SCHEMA_VERSION,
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
    item = resp.json().get("item")
    return _migrate_step(item) if item else item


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
    items = [_migrate_step(item) for item in items]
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
