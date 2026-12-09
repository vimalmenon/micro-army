"""Argus — screenshot a page and suggest UI/UX improvements."""

import logging
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request

from atlas_client import screenshot_url, upload_png
from audit import log_screenshot
from config import settings
from models import HealthResponse, ScreenshotRequest, ScreenshotResponse
from screenshot import capture_png, validate_url
from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler
from vision import suggest_ui_improvements

setup_logging("argus")
logger = logging.getLogger(__name__)

# Rate limiting (per client IP, in-memory sliding window).
_attempts: dict[str, deque] = defaultdict(deque)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting argus...")
    yield
    logger.info("Shutting down argus...")


app = FastAPI(
    title="argus",
    description="Screenshot + UI/UX review microservice",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _rate_limited(ip: str) -> bool:
    now = datetime.now(timezone.utc).timestamp()
    dq = _attempts[ip]
    while dq and dq[0] <= now - settings.rate_window_seconds:
        dq.popleft()
    if len(dq) >= settings.rate_max:
        return True
    dq.append(now)
    return False


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


@app.post("/screenshot", response_model=ScreenshotResponse, tags=["screenshots"])
async def screenshot(body: ScreenshotRequest, request: Request):
    """Capture a full-page screenshot of a URL and suggest UI/UX improvements."""
    ip = _client_ip(request)
    if _rate_limited(ip):
        raise HTTPException(status_code=429, detail="Too many screenshot requests. Try again later.")

    url = body.url
    try:
        url = validate_url(body.url)
    except ValueError as exc:
        await log_screenshot(body.url, False, message=str(exc))
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        png = await capture_png(url, body.full_page, body.viewport_width, body.viewport_height)
    except ValueError as exc:
        await log_screenshot(url, False, message=str(exc))
        raise HTTPException(status_code=413, detail=str(exc))
    except Exception as exc:  # noqa: BLE001 — navigation/timeout failures
        await log_screenshot(url, False, message=f"capture failed: {exc}")
        raise HTTPException(status_code=422, detail=f"could not capture {url}: {exc}")

    name = f"{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}.png"
    try:
        s3_key = await upload_png(png, name)
    except Exception as exc:  # noqa: BLE001
        await log_screenshot(url, False, message=f"storage failed: {exc}")
        raise HTTPException(status_code=502, detail="failed to store screenshot")

    suggestions = await suggest_ui_improvements(png)

    await log_screenshot(url, True, screenshot_key=s3_key, message=f"{len(suggestions)} suggestions")
    return ScreenshotResponse(
        screenshot_key=s3_key,
        screenshot_url=screenshot_url(s3_key),
        suggestions=suggestions,
        captured_at=datetime.now(timezone.utc).isoformat(),
    )
