"""Hermes — sends messages to Telegram via the Bot API."""

from __future__ import annotations

import inspect
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException

from config import settings
import disk_hygiene
from models import (
    DiskHygieneRequest,
    DiskHygieneResponse,
    HealthResponse,
    SendMessageRequest,
    SendMessageResponse,
)
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler
from shared.correlation import CorrelationIdMiddleware
from telegram_sender import telegram_sender

setup_logging("hermes")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting hermes...")
    yield
    logger.info("Shutting down hermes...")


app = FastAPI(
    title="hermes",
    description="Send messages to Telegram via the Bot API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, methods=["GET"])


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse(service="hermes")


def _dispatch(req: SendMessageRequest, parse_mode: str | None) -> SendMessageResponse:
    success, message_id, error = telegram_sender.send(
        text=req.text,
        chat_id=req.chat_id,
        parse_mode=parse_mode,
    )
    if not success:
        logger.error("Failed to send Telegram message: %s", error)
        raise HTTPException(status_code=502, detail=f"Telegram send failed: {error}")

    chat_id = req.chat_id or settings.telegram_chat_id
    return SendMessageResponse(
        message_id=message_id or 0,
        chat_id=chat_id,
        sent_at=datetime.now(timezone.utc).isoformat(),
    )


@app.post("/send", response_model=SendMessageResponse)
async def send_message(req: SendMessageRequest):
    """Send a plain-text (or parsed) message to Telegram."""
    return _dispatch(req, req.parse_mode)


@app.post("/send-html", response_model=SendMessageResponse)
async def send_html(req: SendMessageRequest):
    """Send an HTML-formatted message to Telegram."""
    return _dispatch(req, "HTML")


run_disk_hygiene = disk_hygiene.run_disk_hygiene
_ORIGINAL_RUN_DISK_HYGIENE = run_disk_hygiene


def _disk_hygiene_helper():
    """Pick up either main.run_disk_hygiene or disk_hygiene.run_disk_hygiene patches."""
    if run_disk_hygiene is not _ORIGINAL_RUN_DISK_HYGIENE:
        return run_disk_hygiene
    return disk_hygiene.run_disk_hygiene


async def _run_disk_hygiene(dry_run: bool) -> DiskHygieneResponse:
    try:
        helper = _disk_hygiene_helper()
        try:
            result = helper(dry_run=dry_run)
        except TypeError:
            result = helper()
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, dict):
            freed = result.get("freed_bytes", 0)
            error = result.get("error")
            return DiskHygieneResponse(
                freed_bytes=max(int(freed or 0), 0), error=error
            )
        return DiskHygieneResponse(freed_bytes=max(int(result or 0), 0))
    except Exception as exc:
        logger.error("Disk hygiene failed: %s", exc)
        return DiskHygieneResponse(freed_bytes=0, error=str(exc))


@app.post("/disk-hygiene", response_model=DiskHygieneResponse)
@app.post("/disk/hygiene", response_model=DiskHygieneResponse)
@app.post("/disk/cleanup", response_model=DiskHygieneResponse)
async def disk_hygiene_route(req: DiskHygieneRequest | None = None):
    """Run disk hygiene and return freed bytes, failing soft on errors."""
    dry_run = bool(req.dry_run) if req is not None else False
    return await _run_disk_hygiene(dry_run)
