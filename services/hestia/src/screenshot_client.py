"""Argus screenshot-library client."""

import logging

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)


async def add_screenshot(payload: dict) -> dict:
    """Forward a screenshot add (image upload or URL) to Argus."""
    url = f"{settings.argus_svc_url.rstrip('/')}/upload"
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(url, json=payload, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("argus upload returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"argus upload returned {resp.status_code}")
    return resp.json()


async def list_screenshots() -> list[dict]:
    """Fetch the screenshot library from Argus."""
    url = f"{settings.argus_svc_url.rstrip('/')}/screenshots"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("argus list returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"argus list returned {resp.status_code}")
    return resp.json().get("items", [])


async def get_screenshot(screenshot_id: str) -> dict:
    """Fetch a single screenshot from Argus by id."""
    url = f"{settings.argus_svc_url.rstrip('/')}/screenshots/{screenshot_id}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=correlation_headers())

    if resp.status_code == 404:
        raise UpstreamError(f"screenshot {screenshot_id} not found")
    if resp.status_code != 200:
        logger.error("argus get returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"argus get returned {resp.status_code}")
    return resp.json()
