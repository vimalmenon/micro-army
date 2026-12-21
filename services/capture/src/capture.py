import argparse
import base64
import json
import logging
import os
import sys
from contextlib import nullcontext
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)


def validate_url(url: str) -> str:
    url = url.strip()
    error = "invalid URL: expected an absolute http or https URL with a hostname"
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValueError(error) from exc
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or any(char.isspace() for char in url)
    ):
        raise ValueError(error)
    return url


def capture_png(
    url: str,
    *,
    full_page: bool = True,
    timeout_ms: int = 30000,
    viewport: str = "desktop",
) -> bytes:
    from playwright.sync_api import sync_playwright

    width, height = (390, 844) if viewport == "mobile" else (1440, 900)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            png = page.screenshot(full_page=full_page, type="png")
        finally:
            browser.close()

    if not isinstance(png, bytes) or not png:
        raise RuntimeError("browser did not return PNG bytes")
    return png


def upload_png(
    png: bytes,
    *,
    screenshot_id: str,
    source_url: str,
    argus_url: str,
    scene: str = "",
    website: str = "",
    viewport: str = "",
    scope: str = "",
    client: httpx.Client | None = None,
) -> dict:
    payload = {
        "name": f"{screenshot_id}.png",
        "screenshot_id": screenshot_id,
        "data": base64.b64encode(png).decode("ascii"),
        "url": source_url,
        "scene": scene,
        "website": website,
        "viewport": viewport,
        "scope": scope,
    }
    with (
        nullcontext(client) if client is not None else httpx.Client(timeout=30.0)
    ) as session:
        response = session.post(
            f"{argus_url.rstrip('/')}/upload", json=payload, timeout=30.0
        )
    if response.status_code != 200:
        raise RuntimeError(f"argus upload failed: {response.status_code}")
    result = response.json()
    if not isinstance(result, dict):
        raise RuntimeError("argus upload returned a non-object response")
    return result


def parse_args(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--screenshot-id", required=True)
    parser.add_argument(
        "--argus-url",
        default=os.getenv("ARGUS_SVC_URL")
        or "http://argus.microservices.svc.cluster.local:8000",
    )
    parser.add_argument("--scene", default="")
    parser.add_argument("--website", default="")
    parser.add_argument("--viewport", default="desktop")
    parser.add_argument("--scope", default="")
    parser.add_argument("--timeout-ms", type=int, default=30000)
    parser.add_argument("--no-full-page", dest="full_page", action="store_false")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    args = parse_args(argv)
    screenshot_id = args.screenshot_id
    try:
        url = validate_url(args.url)
        png = capture_png(
            url,
            full_page=args.full_page,
            timeout_ms=args.timeout_ms,
            viewport=args.viewport,
        )
        result = upload_png(
            png,
            screenshot_id=screenshot_id,
            source_url=url,
            argus_url=args.argus_url,
            scene=args.scene,
            website=args.website,
            viewport=args.viewport,
            scope=args.scope,
        )
        print(
            json.dumps(
                {"status": "ok", "screenshot_id": screenshot_id, "screenshot": result}
            )
        )
        return 0
    except Exception as exc:
        logger.error("capture failed for %s: %s", screenshot_id, exc)
        print(
            json.dumps(
                {"status": "error", "screenshot_id": screenshot_id, "error": str(exc)}
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
