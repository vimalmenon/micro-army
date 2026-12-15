"""Horae cron-registry client."""

import logging

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)


def _headers() -> dict[str, str]:
    """Build correlation and optional Horae authentication headers."""
    headers = correlation_headers()
    if settings.horae_api_key:
        headers["X-API-Key"] = settings.horae_api_key
    return headers


async def list_jobs() -> list[dict]:
    """Fetch all cron jobs from Horae."""
    url = f"{settings.horae_svc_url.rstrip('/')}/api/v1/jobs"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=_headers())

    if resp.status_code != 200:
        logger.error("horae list returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"horae list returned {resp.status_code}")
    return resp.json().get("items", [])


async def get_job(name: str) -> dict:
    """Fetch a single cron job from Horae by name."""
    url = f"{settings.horae_svc_url.rstrip('/')}/api/v1/jobs/{name}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=_headers())

    if resp.status_code == 404:
        logger.error("horae job %s not found", name)
        raise UpstreamError(f"job {name} not found")
    if resp.status_code != 200:
        logger.error("horae get returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"horae get returned {resp.status_code}")
    return resp.json()


async def update_job(name: str, fields: dict) -> dict:
    """Update a cron job in Horae."""
    url = f"{settings.horae_svc_url.rstrip('/')}/api/v1/jobs/{name}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.put(url, json=fields, headers=_headers())

    if resp.status_code == 404:
        logger.error("horae job %s not found", name)
        raise UpstreamError(f"job {name} not found")
    if resp.status_code != 200:
        logger.error("horae update returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"horae update returned {resp.status_code}")
    return resp.json().get("job")


async def set_enabled(name: str, enabled: bool) -> dict:
    """Enable or disable a cron job in Horae."""
    url = f"{settings.horae_svc_url.rstrip('/')}/api/v1/jobs/{name}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.patch(
            url, json={"enabled": enabled}, headers=_headers()
        )

    if resp.status_code == 404:
        logger.error("horae job %s not found", name)
        raise UpstreamError(f"job {name} not found")
    if resp.status_code != 200:
        logger.error("horae enable returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"horae enable returned {resp.status_code}")
    return resp.json().get("job")


async def dispatch_job(name: str) -> dict:
    """Dispatch a cron job through Horae."""
    url = f"{settings.horae_svc_url.rstrip('/')}/api/v1/dispatch/{name}"
    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, headers=_headers())

    if resp.status_code == 404:
        logger.error("horae job %s not found", name)
        raise UpstreamError(f"job {name} not found")
    if resp.status_code not in (200, 400):
        logger.error("horae dispatch returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"horae dispatch returned {resp.status_code}")
    return resp.json()
