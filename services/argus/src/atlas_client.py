"""Upload screenshots to the Atlas S3 gateway."""

import base64
import logging

import httpx
from shared.correlation import correlation_headers

from config import settings

logger = logging.getLogger(__name__)

SCREENSHOT_FOLDER = "screenshots"


async def upload_png(png: bytes, name: str) -> str:
    """Upload PNG bytes to Atlas S3 under the 'screenshots' subfolder.

    Returns the S3 object key (e.g. ``images/screenshots/<name>.png``).
    Raises RuntimeError on a non-200 response.
    """
    url = f"{settings.atlas_svc_url.rstrip('/')}/upload"
    payload = {"name": name, "data": base64.b64encode(png).decode(), "key": SCREENSHOT_FOLDER}
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("atlas upload returned %s: %s", resp.status_code, resp.text[:300])
        raise RuntimeError(f"atlas upload returned {resp.status_code}")

    return resp.json().get("s3_key", "")


def screenshot_url(s3_key: str) -> str:
    """Return a retrievable URL for an S3 key via the Atlas /bytes endpoint."""
    name = s3_key.rsplit("/", 1)[-1]
    return f"{settings.atlas_svc_url.rstrip('/')}/bytes?name={name}&key={SCREENSHOT_FOLDER}"
