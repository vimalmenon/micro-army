import logging
from typing import Any

import httpx
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


async def put_item(app: str, id_: str, **fields: Any) -> dict[str, Any]:
    """Upsert a Clio KV item by app and ID."""
    item = {"app": app, "id": id_, **fields}
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=item, headers=correlation_headers())
    except httpx.HTTPError as exc:
        logger.warning("clio put item failed: %s", exc)
        raise RuntimeError("clio put item failed") from exc

    if resp.status_code != 200:
        logger.warning("clio put item returned %s", resp.status_code)
        raise RuntimeError(f"clio put item returned {resp.status_code}")
    return resp.json().get("item", item)
