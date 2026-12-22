"""Clio-backed persistence for versioned design reviews and decisions."""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings
from design_profiles import validate_design_profile
from sophia_models import DesignReview

logger = logging.getLogger(__name__)

APP_PARTITION = "design-reviews"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _put(item: dict) -> dict:
    base = settings.clio_svc_url.rstrip("/")
    url = f"{base}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.error(
            "clio put design review returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio put design review returned {resp.status_code}")
    return resp.json().get("item", item)


async def create_review(
    title: str,
    target: str = "",
    decision: str = "",
    rationale: str = "",
    author: str = "",
    profile: str = "",
) -> dict:
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title is required")
    profile = validate_design_profile(profile)
    now = _now()
    item = {
        "app": APP_PARTITION,
        "id": uuid.uuid4().hex[:12],
        "title": title,
        "profile": profile,
        "target": target,
        "status": "proposed",
        "decision": decision,
        "rationale": rationale,
        "author": author,
        "version": 1,
        "versions": [
            {
                "version": 1,
                "decision": decision,
                "rationale": rationale,
                "author": author,
                "created_at": now,
            }
        ],
        "created_at": now,
        "updated_at": now,
    }
    DesignReview(**item)
    await _put(item)
    return item


async def get_review(review_id: str) -> dict | None:
    base = settings.clio_svc_url.rstrip("/")
    url = f"{base}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            url,
            params={"id": review_id},
            headers=correlation_headers(),
        )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.error(
            "clio get design review returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio get design review returned {resp.status_code}")
    return resp.json().get("item")


async def list_reviews(profile: str | None = None) -> list[dict]:
    base = settings.clio_svc_url.rstrip("/")
    url = f"{base}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_names": {"#app": "app"},
                "expression_attr_values": {":app_val": APP_PARTITION},
                "limit": 200,
            },
            headers=correlation_headers(),
        )
    if resp.status_code != 200:
        logger.error(
            "clio scan design reviews returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio scan design reviews returned {resp.status_code}")
    items = resp.json().get("items", [])
    if profile is not None:
        wanted = validate_design_profile(profile)
        items = [
            item
            for item in items
            if isinstance(item, dict) and (item.get("profile") or "") == wanted
        ]
    items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return items


async def update_review(review_id: str, **fields) -> dict:
    item = await get_review(review_id)
    if item is None:
        raise UpstreamError(f"design review {review_id} not found")

    for field in ("title", "target", "status"):
        if field in fields:
            item[field] = fields[field]
    if "profile" in fields and fields["profile"] is not None:
        new_profile = validate_design_profile(fields["profile"])
        current_profile = item.get("profile") or ""
        if new_profile != current_profile:
            item["profile"] = new_profile

    has_decision = "decision" in fields and fields["decision"] is not None
    has_rationale = "rationale" in fields and fields["rationale"] is not None
    if has_decision or has_rationale:
        now = _now()
        try:
            current_version = int(item.get("version", 1))
        except (TypeError, ValueError):
            current_version = 1
        new_version = current_version + 1
        version = {
            "version": new_version,
            "decision": fields.get("decision", item.get("decision", "")),
            "rationale": fields.get("rationale", item.get("rationale", "")),
            "author": fields.get("author", item.get("author", "")),
            "created_at": now,
        }
        item.setdefault("versions", []).append(version)
        item["version"] = new_version
        item["decision"] = version["decision"]
        item["rationale"] = version["rationale"]
        item["author"] = version["author"]
    elif "author" in fields:
        item["author"] = fields["author"]

    item["updated_at"] = _now()
    DesignReview(**item)
    await _put(item)
    return item


async def get_history(review_id: str) -> list[dict] | None:
    item = await get_review(review_id)
    if item is None:
        return None
    return item.get("versions", [])


async def delete_review(review_id: str) -> bool:
    base = settings.clio_svc_url.rstrip("/")
    url = f"{base}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.delete(
            url,
            params={"id": review_id},
            headers=correlation_headers(),
        )
    if resp.status_code == 404:
        return False
    if resp.status_code != 200:
        logger.error(
            "clio delete design review returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio delete design review returned {resp.status_code}")
    return True
