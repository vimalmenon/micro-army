"""Full-page screenshot capture via Playwright (headless Chromium)."""

import logging
import re
from urllib.parse import urlparse

from config import settings

logger = logging.getLogger(__name__)

# Hosts that a screenshot request must never target (SSRF guard).
_BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]"}
_PRIVATE_RE = re.compile(
    r"^(10\.|127\.|169\.254\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)"
)


def validate_url(url: str) -> str:
    """Validate a target URL. Returns the normalized URL or raises ValueError.

    Rejects anything that is not http(s) or that resolves to a loopback/private
    host, to keep the screenshot service from being used as an SSRF pivot.
    """
    url = (url or "").strip()
    if not url:
        raise ValueError("url is required")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("url must use http or https")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("url must include a host")
    if host in _BLOCKED_HOSTS or _PRIVATE_RE.match(host):
        raise ValueError("url resolves to a non-public host")
    return url


async def capture_png(url: str, full_page: bool, width: int, height: int) -> bytes:
    """Render ``url`` in headless Chromium and return the full-page PNG bytes.

    Raises ValueError on an oversize result, RuntimeError on navigation failure.
    """
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page(viewport={"width": width, "height": height})
            await page.goto(
                url, wait_until="networkidle", timeout=settings.navigation_timeout_ms
            )
            png = await page.screenshot(full_page=full_page, type="png")
        finally:
            await browser.close()

    if len(png) > settings.max_png_bytes:
        raise ValueError(f"screenshot exceeds {settings.max_png_bytes} bytes")
    return png
