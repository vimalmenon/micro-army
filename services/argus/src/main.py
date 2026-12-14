"""Argus — screenshot library service (images in Atlas S3, metadata in Clio)."""

import logging
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request

from atlas_client import image_url, upload_image
from config import settings
from models import DeleteResponse, HealthResponse, ScreenshotListResponse, ScreenshotRecord, UploadRequest
from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler
from store import delete_screenshot, get_screenshot, list_screenshots, save_screenshot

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
    description="Screenshot library microservice",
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


@app.post("/upload", response_model=ScreenshotRecord, tags=["screenshots"])
async def upload(body: UploadRequest, request: Request):
    """Add a screenshot: upload an image (base64) or reference a URL, with scene + website tags."""
    ip = _client_ip(request)
    if _rate_limited(ip):
        raise HTTPException(status_code=429, detail="Too many uploads. Try again later.")

    if not body.data and not body.url:
        raise HTTPException(status_code=400, detail="provide either data (base64 image) or url")

    name = (body.name or "").strip() or (
        f"{uuid.uuid4().hex[:12]}.png" if body.data else uuid.uuid4().hex[:12]
    )

    s3_key = None
    link = None
    if body.data:
        try:
            s3_key = await upload_image(body.data, name, key=body.key)
            link = image_url(s3_key, body.key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception:  # noqa: BLE001
            raise HTTPException(status_code=502, detail="failed to store image")

    record = await save_screenshot(
        name=name,
        scene=body.scene.strip(),
        website=body.website.strip(),
        s3_key=s3_key,
        url=link,
        source_url=(body.url or "").strip() or None,
        viewport=body.viewport,
        scope=body.scope,
    )
    return ScreenshotRecord(**record)


@app.get("/screenshots", response_model=ScreenshotListResponse, tags=["screenshots"])
async def screenshots(
    page: str | None = None,
    viewport: str | None = None,
    since: str | None = None,
):
    """List the screenshot library, newest first."""
    items = await list_screenshots(page, viewport, since)
    return ScreenshotListResponse(items=[ScreenshotRecord(**i) for i in items])


@app.get("/screenshots/{screenshot_id}", response_model=ScreenshotRecord, tags=["screenshots"])
async def screenshot(screenshot_id: str):
    item = await get_screenshot(screenshot_id)
    if item is None:
        raise HTTPException(status_code=404, detail="screenshot not found")
    return ScreenshotRecord(**item)


@app.delete("/screenshots/{screenshot_id}", response_model=DeleteResponse, tags=["screenshots"])
async def delete_screenshot_endpoint(screenshot_id: str):
    """Delete a screenshot record (and its S3 image)."""
    deleted = await delete_screenshot(screenshot_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="screenshot not found")
    return DeleteResponse(deleted=True)
