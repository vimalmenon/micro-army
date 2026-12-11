"""Clio-backed persistence for the PO/Oracle/Designer Q&A section."""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

APP_PARTITION = "qa"
ROLES = {"product-owner", "oracle", "ux-designer"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _put(item: dict) -> dict:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.error("clio put qa returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio put qa returned {resp.status_code}")
    return resp.json().get("item", item)


async def create_question(role: str, question: str, author: str = "admin") -> dict:
    role = role.lower()
    if role not in ROLES:
        raise UpstreamError(f"unknown role {role}")
    item = {
        "app": APP_PARTITION,
        "id": uuid.uuid4().hex[:12],
        "role": role,
        "question": question,
        "answer": "",
        "status": "open",
        "author": author,
        "created_at": _now(),
        "answered_at": None,
    }
    await _put(item)
    return item


async def list_questions() -> list[dict]:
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
        logger.error("clio scan qa returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio scan qa returned {resp.status_code}")
    items = resp.json().get("items", [])
    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return items


async def get_question(qid: str) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            url,
            params={"id": qid},
            headers=correlation_headers(),
        )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.error("clio get qa returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio get qa returned {resp.status_code}")
    return resp.json().get("item")


async def answer_question(qid: str, answer: str, author: str = "admin") -> dict:
    item = await get_question(qid)
    if item is None:
        raise UpstreamError(f"question {qid} not found")
    item["answer"] = answer
    item["status"] = "answered"
    item["answered_at"] = _now()
    item["answered_by"] = author
    item["app"] = APP_PARTITION
    item["id"] = qid
    await _put(item)
    return item
