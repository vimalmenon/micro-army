"""Notification facade service for channel-agnostic notifications."""

import logging
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware
from shared.correlation import CorrelationIdMiddleware, correlation_headers

setup_logging("notifications")
logger = logging.getLogger(__name__)

HERMES_SVC_URL = os.getenv(
    "HERMES_SVC_URL", "http://hermes.microservices.svc.cluster.local:8000"
).rstrip("/")
IRIS_SVC_URL = os.getenv(
    "IRIS_SVC_URL", "http://iris.microservices.svc.cluster.local:8000"
).rstrip("/")


class NotifyRequest(BaseModel):
    """Request body for POST /notify."""

    channel: str = Field(..., description="Notification channel: 'telegram' or 'email'")
    template: str = Field(..., description="Notification template or message text")
    recipients: list[str] = Field(
        default_factory=list, description="Optional list of recipients (for email)"
    )
    subject: str | None = Field(
        default=None, description="Email subject (required for email channel)"
    )


class NotifyResponse(BaseModel):
    """Response body for POST /notify."""

    sent: int = Field(..., description="Number of notifications sent successfully")
    failed: int = Field(..., description="Number of notifications that failed")
    channel: str = Field(..., description="Channel used")


class HealthResponse(BaseModel):
    """Health check response."""

    service: str = "notifications"
    status: str = "healthy"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage HTTP client lifecycle."""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
    ) as client:
        app.state.http_client = client
        yield


app = FastAPI(
    title="notifications",
    description="Notification facade for Hermes (Telegram) and Iris (email)",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)


@app.get("/health", response_model=HealthResponse)
async def health():
    """Health check endpoint."""
    return HealthResponse()


async def _send_telegram(client: httpx.AsyncClient, template: str) -> bool:
    """Send a Telegram message via Hermes."""
    url = f"{HERMES_SVC_URL}/send-html"
    try:
        response = await client.post(
            url,
            json={"text": template},
            headers=correlation_headers(),
        )
        if response.status_code >= 400:
            logger.error(
                "hermes send-html returned %s: %s",
                response.status_code,
                response.text,
            )
            return False
        return True
    except Exception as exc:
        logger.error("hermes send-html failed: %s", exc)
        return False


async def _send_email(
    client: httpx.AsyncClient,
    template: str,
    recipients: list[str],
    subject: str | None,
) -> int:
    """Send emails via Iris. Returns number of successful sends."""
    if not recipients:
        logger.warning("email channel requires recipients list")
        return 0
    if not subject:
        logger.warning("email channel requires subject")
        return 0

    url = f"{IRIS_SVC_URL}/email"
    sent = 0
    for recipient in recipients:
        try:
            response = await client.post(
                url,
                json={
                    "to": recipient,
                    "subject": subject,
                    "body": template,
                },
                headers=correlation_headers(),
            )
            if response.status_code < 400:
                sent += 1
            else:
                logger.error(
                    "iris email to %s returned %s: %s",
                    recipient,
                    response.status_code,
                    response.text,
                )
        except Exception as exc:
            logger.error("iris email to %s failed: %s", recipient, exc)
    return sent


@app.post("/notify", response_model=NotifyResponse)
async def notify(request: NotifyRequest) -> NotifyResponse:
    """Send a notification via the specified channel.

    Fans out to Hermes (Telegram) or Iris (email) based on the channel parameter.
    """
    client = app.state.http_client

    if request.channel == "telegram":
        success = await _send_telegram(client, request.template)
        return NotifyResponse(
            sent=1 if success else 0,
            failed=0 if success else 1,
            channel="telegram",
        )
    elif request.channel == "email":
        sent = await _send_email(
            client, request.template, request.recipients, request.subject
        )
        failed = len(request.recipients) - sent
        return NotifyResponse(
            sent=sent,
            failed=failed,
            channel="email",
        )
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown channel '{request.channel}'. Supported: telegram, email",
        )
