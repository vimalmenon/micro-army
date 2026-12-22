"""Argus screenshot-library client."""

import logging
from urllib.parse import quote

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


async def get_viewport_coverage(profile: str) -> dict:
    """Fetch the viewport coverage report for a profile from Argus."""
    url = f"{settings.argus_svc_url.rstrip('/')}/profiles/{quote(profile, safe='')}/coverage"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=correlation_headers())

    if resp.status_code == 404:
        raise UpstreamError(f"coverage for profile {profile} not found")
    if resp.status_code != 200:
        logger.error(
            "argus coverage returned %s: %s", resp.status_code, resp.text[:300]
        )
        raise UpstreamError(f"argus coverage returned {resp.status_code}")
    return resp.json()


async def add_screenshot(payload: dict) -> dict:
    """Forward a screenshot add (image upload or URL) to Argus."""
    url = f"{settings.argus_svc_url.rstrip('/')}/upload"
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(url, json=payload, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("argus upload returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"argus upload returned {resp.status_code}")
    return resp.json()


async def list_screenshots(
    page: str | None = None, viewport: str | None = None, since: str | None = None
) -> list[dict]:
    """Fetch the screenshot library from Argus, optionally filtered by page/viewport/since."""
    url = f"{settings.argus_svc_url.rstrip('/')}/screenshots"
    params: dict = {}
    if page:
        params["page"] = page
    if viewport:
        params["viewport"] = viewport
    if since:
        params["since"] = since
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            url, params=params or None, headers=correlation_headers()
        )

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


async def delete_screenshot(screenshot_id: str) -> bool:
    """Delete a screenshot record through Argus."""
    url = f"{settings.argus_svc_url.rstrip('/')}/screenshots/{screenshot_id}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.delete(url, headers=correlation_headers())

    if resp.status_code == 404:
        raise UpstreamError(f"screenshot {screenshot_id} not found")
    if resp.status_code != 200:
        logger.error("argus delete returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"argus delete returned {resp.status_code}")
    return resp.json().get("deleted", True)


async def get_screenshot_image(screenshot_id: str) -> bytes:
    """Fetch the raw image bytes for a screenshot."""
    rec = await get_screenshot(screenshot_id)
    if not rec.get("url"):
        raise UpstreamError("screenshot has no image")

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(rec["url"], headers=correlation_headers())
    if resp.status_code != 200:
        raise UpstreamError(f"image fetch returned {resp.status_code}")
    return resp.content
