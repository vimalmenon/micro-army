"""Argus — media upload service (images stored in Atlas S3)."""

import logging
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request

from atlas_client import image_url, upload_image
from audit import log_upload
from config import settings
from models import HealthResponse, UploadRequest, UploadResponse
from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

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
    description="Media upload microservice",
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


@app.post("/upload", response_model=UploadResponse, tags=["upload"])
async def upload(body: UploadRequest, request: Request):
    """Upload an image to Atlas S3 and return a retrievable link."""
    ip = _client_ip(request)
    if _rate_limited(ip):
        raise HTTPException(status_code=429, detail="Too many uploads. Try again later.")

    name = body.name.strip() or f"{uuid.uuid4().hex[:12]}.png"
    try:
        s3_key = await upload_image(body.data, name, key=body.key)
    except ValueError as exc:
        await log_upload(name, False, message=str(exc))
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        await log_upload(name, False, message=f"storage failed: {exc}")
        raise HTTPException(status_code=502, detail="failed to store image")

    await log_upload(name, True, object_key=s3_key, message="stored")
    return UploadResponse(
        s3_key=s3_key,
        url=image_url(s3_key, body.key),
        uploaded_at=datetime.now(timezone.utc).isoformat(),
    )
