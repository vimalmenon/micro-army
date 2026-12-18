import logging

import httpx
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


async def get_item(app: str, id_: str) -> dict | None:
    """Read a Clio item by application and identifier."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{app}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                url,
                params={"id": id_},
                headers=correlation_headers(),
            )
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            logger.warning("clio get item returned %s", response.status_code)
            return None
        return response.json().get("item")
    except Exception as exc:
        logger.warning("clio get item failed: %s", exc)
        return None


async def put_item(app: str, id_: str, **fields) -> dict:
    """Upsert a Clio item by application and identifier."""
    item = {"app": app, "id": id_, **fields}
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json=item,
                headers=correlation_headers(),
            )
    except Exception as exc:
        logger.error("clio put item failed: %s", exc)
        raise RuntimeError("clio put item failed") from exc

    if response.status_code != 200:
        logger.error("clio put item returned %s", response.status_code)
        raise RuntimeError(f"clio put item returned {response.status_code}")
    return response.json().get("item", item)


async def query_items(app: str) -> list[dict]:
    """Query all Clio items for an application."""
    payload = {
        "key_condition_expression": "app = :app",
        "expression_attr_values": {":app": app},
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/query"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json=payload,
                headers=correlation_headers(),
            )
        if response.status_code != 200:
            logger.warning("clio query items returned %s", response.status_code)
            return []
        return response.json().get("items", [])
    except Exception as exc:
        logger.warning("clio query items failed: %s", exc)
        return []


async def add_comment(app: str, id_: str, body: str) -> dict:
    """Post a comment to a Clio story's comment endpoint."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{app}/{id_}/comments"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json={"body": body},
                headers=correlation_headers(),
            )
    except Exception as exc:
        logger.warning("clio add comment failed: %s", exc)
        raise RuntimeError("clio add comment failed") from exc
    if not 200 <= response.status_code < 300:
        logger.warning("clio add comment returned %s", response.status_code)
        raise RuntimeError(f"clio add comment returned {response.status_code}")
    try:
        return response.json()
    except ValueError:
        return {}
