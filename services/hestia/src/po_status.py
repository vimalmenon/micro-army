"""Capture status and pending UX suggestions backing the PO dashboard panel."""

import logging
from datetime import datetime, timezone
from json import JSONDecodeError

import httpx
from agent_outcomes import SIGNAL_ACCEPTED, SIGNAL_REJECTED
from agent_outcomes import record_feedback_outcome as record_outcome
from athena_client import UpstreamError
from clio_client import put_item
from config import settings
from fail_soft import fail_soft_call

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)
CAPTURE_STATUS_APP = "capture-status"
UX_SUGGESTIONS_APP = "ux-suggestions"
DEFAULT_SUGGESTION_LIMIT = 5
MAX_SUGGESTION_LIMIT = 25


class SuggestionNotFoundError(LookupError):
    """Raised when a UX suggestion id does not exist."""


class SuggestionStateError(RuntimeError):
    """Raised when a UX suggestion is not pending."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clio_payload(resp: httpx.Response, operation: str) -> dict:
    if resp.status_code != 200:
        logger.error("%s returned %s: %s", operation, resp.status_code, resp.text[:300])
        raise UpstreamError(f"{operation} returned {resp.status_code}")
    try:
        payload = resp.json()
    except ValueError as exc:
        raise UpstreamError(f"{operation} returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise UpstreamError(f"{operation} returned an invalid payload")
    return payload


async def _scan_app(app: str) -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    operation = f"clio scan {app}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                json={
                    "filter_expression": "#app = :app_val",
                    "expression_attr_names": {"#app": "app"},
                    "expression_attr_values": {":app_val": app},
                    "limit": 200,
                },
                headers=correlation_headers(),
            )
    except httpx.HTTPError as exc:
        logger.error("%s failed: %s", operation, exc)
        raise UpstreamError(f"{operation} failed: {exc}") from exc
    items = _clio_payload(resp, operation).get("items", [])
    return items if isinstance(items, list) else []


async def get_item(app: str, id_: str) -> dict | None:
    """Unlike the shared Clio lookup, distinguish a missing item from failure."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{app}"
    operation = f"clio get {app}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url, params={"id": id_}, headers=correlation_headers()
            )
    except httpx.HTTPError as exc:
        raise UpstreamError(f"{operation} failed: {exc}") from exc
    if resp.status_code == 404:
        return None
    item = _clio_payload(resp, operation).get("item")
    if not isinstance(item, dict):
        raise UpstreamError(f"{operation} returned an invalid item")
    return item


def _nonneg_int(value: object) -> int:
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return value if type(value) is int and value >= 0 else 0


def _priority(value: object) -> int:
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    return max(1, min(4, value)) if type(value) is int else 3


def _capture_state(last_run: object, last_success: object, failures: int) -> str:
    if failures > 0:
        return "failed"
    if last_run and last_success and str(last_success) >= str(last_run):
        return "ok"
    return "warning" if last_run else "unknown"


def normalize_capture_status(item: dict) -> dict:
    source = str(item.get("source") or item.get("id") or "unknown").strip() or "unknown"
    last_run = item.get("last_run") or None
    last_success = item.get("last_success") or None
    failures = _nonneg_int(item.get("failures", item.get("failed")))
    return {
        "source": source,
        "last_run": last_run,
        "last_success": last_success,
        "items_captured": _nonneg_int(item.get("items_captured", item.get("captured"))),
        "failures": failures,
        "status": _capture_state(last_run, last_success, failures),
    }


async def list_capture_status() -> list[dict]:
    items = await _scan_app(CAPTURE_STATUS_APP)
    return sorted(
        (normalize_capture_status(item) for item in items if isinstance(item, dict)),
        key=lambda item: (item["source"].casefold(), item["source"]),
    )


def normalize_ux_suggestion(item: dict) -> dict:
    return {
        "id": str(item.get("id") or "").strip(),
        "title": str(item.get("title") or "").strip() or "Untitled UX suggestion",
        "description": str(item.get("description") or ""),
        "priority": _priority(item.get("priority")),
        "source": str(item.get("source") or "UX Designer"),
        "created_at": str(item.get("created_at") or ""),
        "status": str(item.get("status") or "pending").strip().lower() or "pending",
        "created_identifier": item.get("created_identifier") or None,
    }


def _clamp_limit(limit: int | str | None) -> int:
    try:
        value = int(limit) if limit is not None else DEFAULT_SUGGESTION_LIMIT
    except (TypeError, ValueError):
        value = DEFAULT_SUGGESTION_LIMIT
    return max(1, min(MAX_SUGGESTION_LIMIT, value))


async def list_ux_suggestions(
    limit: int | str | None = DEFAULT_SUGGESTION_LIMIT,
) -> list[dict]:
    items = await _scan_app(UX_SUGGESTIONS_APP)
    normalized = (
        normalize_ux_suggestion(item) for item in items if isinstance(item, dict)
    )
    pending = sorted(
        (item for item in normalized if item["id"] and item["status"] == "pending"),
        key=lambda item: item["id"],
    )
    pending.sort(key=lambda item: item["created_at"], reverse=True)
    pending.sort(key=lambda item: item["priority"])
    return pending[: _clamp_limit(limit)]


async def create_story_from_ux_suggestion(suggestion_id: str) -> dict:
    item = await get_item(UX_SUGGESTIONS_APP, suggestion_id)
    if item is None:
        raise SuggestionNotFoundError("UX suggestion not found")
    suggestion = normalize_ux_suggestion(item)
    if suggestion["status"] != "pending":
        raise SuggestionStateError(f"UX suggestion is already {suggestion['status']}")

    description = suggestion["description"].strip()
    source = suggestion["source"].strip() or "UX Designer"
    attribution = f"Suggested by {source}"
    description = f"{description}\n\n{attribution}" if description else attribution

    from po import create_story

    created = await create_story(
        suggestion["title"], description, suggestion["priority"]
    )
    identifier = str(created.get("identifier") or "")
    if not identifier:
        raise UpstreamError("story creation returned no identifier")

    updated = {key: value for key, value in item.items() if key not in ("app", "id")}
    updated.update(status="consumed", created_identifier=identifier, consumed_at=_now())
    await put_item(UX_SUGGESTIONS_APP, suggestion_id, **updated)
    await fail_soft_call(
        record_outcome,
        "ux-designer",
        suggestion_id,
        SIGNAL_ACCEPTED,
        suggestion["title"],
        message=f"could not record agent outcome for {suggestion_id}",
        level=logging.WARNING,
    )
    logger.info("created story %s from UX suggestion %s", identifier, suggestion_id)
    return {
        "identifier": identifier,
        "url": created.get("url"),
        "suggestion_id": suggestion_id,
    }


async def dismiss_ux_suggestion(suggestion_id: str) -> dict:
    item = await get_item(UX_SUGGESTIONS_APP, suggestion_id)
    if item is None:
        raise SuggestionNotFoundError("UX suggestion not found")
    suggestion = normalize_ux_suggestion(item)
    if suggestion["status"] == "pending":
        fields = {key: value for key, value in item.items() if key not in ("app", "id")}
        fields.update(status="dismissed", updated_at=_now())
        try:
            await put_item(UX_SUGGESTIONS_APP, suggestion_id, **fields)
        except (httpx.HTTPError, JSONDecodeError) as exc:
            raise UpstreamError("could not dismiss UX suggestion in Clio") from exc
        suggestion["status"] = "dismissed"
    elif suggestion["status"] != "dismissed":
        raise SuggestionStateError(f"UX suggestion is already {suggestion['status']}")

    await fail_soft_call(
        record_outcome,
        "ux-designer",
        suggestion_id,
        SIGNAL_REJECTED,
        suggestion["title"],
        message=f"could not record agent outcome for {suggestion_id}",
        level=logging.WARNING,
    )
    return suggestion
