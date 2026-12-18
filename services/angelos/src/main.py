"""
Messages microservice — public contact form submission for the website.

Posts messages to dynamo-svc's REST API instead of calling DynamoDB directly.

Public endpoints only: POST /messages (rate-limited), /subscribe, /unsubscribe.
All admin reads/writes (list messages, leads, subscribers) live on hestia, which is
Cognito-gated — they were removed from here to close the unauthenticated data leak.
"""

import logging
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from shared.correlation import CorrelationIdMiddleware, correlation_headers
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

from config import settings
from models import CreateMessageRequest, HealthResponse, MessageResponse
from notifications import send_contact_notification

setup_logging("angelos")
logger = logging.getLogger(__name__)

# DynamoDB partition key following CA# convention for single-table design
APP_PARTITION = "CA#ContactSubmission"

# ─── Contact-form rate limiting (per client IP, in-memory) ─────
_attempts: dict[str, deque] = defaultdict(deque)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting angelos...")
    yield
    logger.info("Shutting down angelos...")


app = FastAPI(
    title="angelos",
    description="Website contact form submission microservice",
    version="1.0.0",
    lifespan=lifespan,
)

# ─── CORS (public contact form only) ───
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://completeautomate.com",
        "https://www.completeautomate.com",
        "https://vimalmenon.com",
        "https://www.vimalmenon.com",
    ],
    allow_methods=["POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    max_age=600,
)

# ─── Prometheus metrics ─────────────────────────
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _notify_hestia(message: dict) -> bool:
    """Best-effort Hestia push for a created contact message (never raises)."""
    subject = str(message.get("subject") or "").strip()
    body = str(message.get("message") or "").strip()
    message_id = message.get("id")
    url = f"/messages/{message_id}" if message_id else None
    try:
        return await send_contact_notification(
            "New contact message",
            (subject or body)[:1000],
            url,
            message_id=message_id,
        )
    except Exception as exc:
        logger.warning("contact notification failed: %s", exc)
        return False


def _client_ip(request: Request) -> str:
    """Best-effort client IP, trusting the Traefik X-Forwarded-For when present."""
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _rate_limited(ip: str) -> bool:
    """Sliding-window check: True if this IP has exceeded the submission budget."""
    now = datetime.now(timezone.utc).timestamp()
    dq = _attempts[ip]
    while dq and dq[0] <= now - settings.contact_rate_window_seconds:
        dq.popleft()
    if len(dq) >= settings.contact_rate_max:
        return True
    dq.append(now)
    return False


# ─── Root redirect ──────────────────────────────


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/docs")


# ─── Health ─────────────────────────────────────


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


# ─── Submit Message (rate-limited) ──────────────


@app.post(
    "/messages", response_model=MessageResponse, status_code=201, tags=["messages"]
)
async def submit_message(body: CreateMessageRequest, request: Request):
    """Submit a contact form message via dynamo-svc API."""
    ip = _client_ip(request)
    if _rate_limited(ip):
        raise HTTPException(
            status_code=429,
            detail="Too many submissions. Please try again later.",
        )

    now = _now()
    item = {
        "app": APP_PARTITION,
        "id": str(uuid.uuid4()),
        "name": body.name.strip(),
        "email": body.email.strip().lower(),
        "subject": body.subject.strip(),
        "message": body.message.strip(),
        "read": False,
        "created_at": now,
        "updated_at": now,
    }

    dynamo_svc_url = settings.dynamo_svc_url.rstrip("/")

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{dynamo_svc_url}/vimal/item", json=item, headers=correlation_headers()
        )

    if resp.status_code != 200:
        logger.error("dynamo-svc returned %s: %s", resp.status_code, resp.text[:200])
        raise HTTPException(
            status_code=502,
            detail=f"Failed to store message: upstream returned {resp.status_code}",
        )

    logger.info(
        "Message submitted: id=%s from=%s subject=%s",
        item["id"],
        item["email"],
        item["subject"],
    )
    try:
        await _notify_hestia(item)
    except Exception as exc:
        logger.warning("contact notification failed: %s", exc)
    return MessageResponse(id=item["id"])


# ─── Subscribe / Unsubscribe Proxies (→ Iris) ─────


@app.post("/subscribe", status_code=201, tags=["subscribers"])
async def subscribe(req: dict):
    """Sign up for email updates — proxies to Iris."""
    iris_url = settings.iris_svc_url.rstrip("/")
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{iris_url}/subscribe", json=req, headers=correlation_headers()
        )
    return JSONResponse(content=resp.json(), status_code=resp.status_code)


@app.post("/unsubscribe", tags=["subscribers"])
async def unsubscribe(req: dict):
    """Unsubscribe from email updates — proxies to Iris."""
    iris_url = settings.iris_svc_url.rstrip("/")
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{iris_url}/unsubscribe", json=req, headers=correlation_headers()
        )
    return JSONResponse(content=resp.json(), status_code=resp.status_code)


_HESTIA_SUBSCRIBER_COUNT: int | None = None
_NOTIFY_BODY_LIMIT = 200


async def _notify_hestia(message: dict) -> None:
    """Best-effort push to Hestia when a contact message is created.

    Returns early without any HTTP call when Hestia push config is missing or
    the subscriber count is zero. Any failure is logged as a warning and never
    raised to the caller.
    """
    if not settings.hestia_svc_url or not settings.hestia_api_key:
        return

    subscriber_count = message.get("subscriber_count", message.get("subscribers_count"))
    if subscriber_count is None and isinstance(
        message.get("subscribers"), (list, tuple)
    ):
        subscriber_count = len(message["subscribers"])
    if _HESTIA_SUBSCRIBER_COUNT is not None:
        subscriber_count = _HESTIA_SUBSCRIBER_COUNT
    if subscriber_count is not None and int(subscriber_count) <= 0:
        return

    subject = str(message.get("subject") or "").strip()
    body = subject or str(message.get("message") or "").strip()[:_NOTIFY_BODY_LIMIT]
    message_id = message.get("id")
    payload = {
        "title": "New contact message",
        "body": body,
        "url": f"/messages/{message_id}",
    }
    headers = {
        **correlation_headers(),
        "X-API-Key": settings.hestia_api_key,
    }
    try:
        endpoint = f"{settings.hestia_svc_url.rstrip('/')}/api/v1/push/send"
        async with httpx.AsyncClient(timeout=3.0) as client:
            await client.post(endpoint, json=payload, headers=headers)
    except Exception as exc:
        logger.warning("hestia push notification failed: %s", exc)
