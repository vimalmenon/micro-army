"""Sophia — RAG Q&A microservice.

Goddess of wisdom. Answers questions by searching the Athena wiki for
relevant articles, assembling a context, and generating a grounded answer
via Pythia (the LLM service), citing the sources used.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException

from athena_client import UpstreamError
from auth.dependencies import require_admin
from clio_client import put_wiki_article
from linear_client import get_backlog
from log_rag import answer_logs
from models import (
    AskLogsRequest,
    AskRequest,
    AskResponse,
    BacklogItem,
    BacklogResponse,
    HealthResponse,
    WikiWriteRequest,
    WikiWriteResponse,
)
from rag import answer
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("sophia")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting sophia...")
    yield
    logger.info("Shutting down sophia...")


app = FastAPI(
    title="sophia",
    description="RAG Q&A — grounded answers from the Athena wiki via Pythia",
    version="1.0.0",
    lifespan=lifespan,
)

# ─── Prometheus metrics ─────────────────────────
app.add_middleware(MetricsMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


# ─── Health ─────────────────────────────────────


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


# ─── Ask ────────────────────────────────────────


@app.post("/ask", response_model=AskResponse, tags=["ask"])
async def ask(body: AskRequest):
    """Answer a question using RAG over the Athena wiki."""
    try:
        result = await answer(body.question)
    except UpstreamError as exc:
        logger.error("upstream error while answering: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return AskResponse(**result)


# ─── Ask Logs ───────────────────────────────────


@app.post(
    "/ask-logs",
    response_model=AskResponse,
    tags=["ask"],
    dependencies=[Depends(require_admin)],
)
async def ask_logs(body: AskLogsRequest):
    """Answer a question grounded in cluster logs queried from Loki."""
    try:
        result = await answer_logs(body.question)
    except UpstreamError as exc:
        logger.error("upstream error while answering logs: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return AskResponse(**result)


# ─── Product Owner (AI-PO) ──────────────────────


@app.get(
    "/po/backlog",
    response_model=BacklogResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_backlog():
    """Return the Linear COM backlog (stories + epics)."""
    try:
        items = await get_backlog()
    except UpstreamError as exc:
        logger.error("upstream error reading backlog: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return BacklogResponse(items=[BacklogItem(**item) for item in items])


@app.post(
    "/po/wiki",
    response_model=WikiWriteResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_wiki(body: WikiWriteRequest):
    """Upsert a wiki article (e.g. product/roadmap)."""
    try:
        await put_wiki_article(body.id, body.title, body.content, body.tags)
    except UpstreamError as exc:
        logger.error("upstream error writing wiki: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return WikiWriteResponse(id=body.id, title=body.title)
