"""Upload images to the Atlas S3 gateway."""

import base64
import logging

import httpx
from shared.correlation import correlation_headers

from config import settings

logger = logging.getLogger(__name__)


async def upload_image(data_b64: str, name: str, key: str | None = None) -> str:
    """Upload base64-encoded bytes to Atlas S3. Returns the S3 object key.

    Raises ValueError on invalid base64, RuntimeError on a non-200 response.
    """
    try:
        base64.b64decode(data_b64, validate=True)
    except Exception:  # noqa: BLE001
        raise ValueError("invalid base64 data")

    payload: dict = {"name": name, "data": data_b64}
    if key:
        payload["key"] = key

    url = f"{settings.atlas_svc_url.rstrip('/')}/upload"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("atlas upload returned %s: %s", resp.status_code, resp.text[:300])
        raise RuntimeError(f"atlas upload returned {resp.status_code}")

    return resp.json().get("s3_key", "")


def image_url(s3_key: str, key: str | None = None) -> str:
    """Return a retrievable URL for an S3 key via the Atlas /bytes endpoint."""
    name = s3_key.rsplit("/", 1)[-1]
    query = f"name={name}"
    if key:
        query += f"&key={key}"
    return f"{settings.atlas_svc_url.rstrip('/')}/bytes?{query}"


async def delete_image(s3_key: str) -> None:
    """Best-effort delete of an image from Atlas S3 (fail-soft)."""
    parts = s3_key.rstrip("/").split("/")
    name = parts[-1]
    key = "/".join(parts[1:-1]) if len(parts) > 2 else None
    params = {"name": name}
    if key:
        params["key"] = key

    url = f"{settings.atlas_svc_url.rstrip('/')}/delete"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.delete(url, params=params, headers=correlation_headers())
        if resp.status_code != 200:
            logger.warning("atlas delete returned %s: %s", resp.status_code, resp.text[:300])
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to delete atlas image: %s", exc)
