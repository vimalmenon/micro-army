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
    CreateStoryRequest,
    CreateStoryResponse,
    DecisionRequest,
    DecisionResponse,
    DigestResponse,
    DriftResponse,
    HealthResponse,
    NextSuggestion,
    RegenerateRequest,
    ScriptJob,
    ScriptJobListResponse,
    ScriptJobRequest,
    SuggestImprovementsResponse,
    SuggestNextResponse,
    TopicSuggestRequest,
    TopicSuggestResponse,
    WikiWriteRequest,
    WikiWriteResponse,
)
from jobs import create_job, get_job, list_jobs, update_job
from po import create_story, decide, detect_drift, digest, suggest_improvements, suggest_next
from rag import answer
from runner import start_job
from script_writer import suggest_topics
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


@app.post(
    "/po/suggest-next",
    response_model=SuggestNextResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_suggest_next():
    """Suggest the next story to pick up, with LLM reasoning."""
    try:
        result = await suggest_next()
    except UpstreamError as exc:
        logger.error("upstream error suggesting next: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return SuggestNextResponse(
        recommendation=result["recommendation"],
        backlog=[NextSuggestion(**item) for item in result["backlog"]],
    )


@app.post(
    "/po/suggest-improvements",
    response_model=SuggestImprovementsResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_suggest_improvements():
    """Propose improvements (propose-only — nothing is auto-created)."""
    try:
        result = await suggest_improvements()
    except UpstreamError as exc:
        logger.error("upstream error suggesting improvements: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return SuggestImprovementsResponse(**result)


@app.post(
    "/po/wiki/drift",
    response_model=DriftResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_wiki_drift():
    """Detect wiki drift (propose-only — returns findings)."""
    try:
        result = await detect_drift()
    except UpstreamError as exc:
        logger.error("upstream error detecting drift: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DriftResponse(**result)


@app.post(
    "/po/create-story",
    response_model=CreateStoryResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_create_story(body: CreateStoryRequest):
    """Create a Linear story from an approved suggestion."""
    try:
        result = await create_story(body.title, body.description, body.priority, body.parent)
    except UpstreamError as exc:
        logger.error("upstream error creating story: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return CreateStoryResponse(**result)


@app.post(
    "/po/decision",
    response_model=DecisionResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_decision(body: DecisionRequest):
    """Apply a product-owner decision (approved/denied/postponed) and log it to the wiki."""
    try:
        result = await decide(body.title, body.description, body.priority, body.decision)
    except UpstreamError as exc:
        logger.error("upstream error recording decision: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DecisionResponse(**result)


@app.post(
    "/po/digest",
    response_model=DigestResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_digest():
    """Aggregate next + improvements + drift into one digest."""
    try:
        result = await digest()
    except UpstreamError as exc:
        logger.error("upstream error building digest: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DigestResponse(**result)


# ─── YouTube Script Writer ──────────────────────


@app.post(
    "/script/jobs",
    response_model=ScriptJob,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_submit(body: ScriptJobRequest):
    """Submit a script job (research -> outline -> script -> metadata)."""
    job = await create_job(
        body.topic,
        body.focus_points,
        audience=body.audience,
        length=body.length,
        tone=body.tone,
    )
    start_job(job["id"])
    return ScriptJob(**job)


@app.get(
    "/script/jobs",
    response_model=ScriptJobListResponse,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_list():
    """List all script jobs."""
    return ScriptJobListResponse(jobs=[ScriptJob(**j) for j in await list_jobs()])


@app.get(
    "/script/jobs/{job_id}",
    response_model=ScriptJob,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_get(job_id: str):
    """Get one script job by id."""
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return ScriptJob(**job)


@app.post(
    "/script/jobs/{job_id}/regenerate",
    response_model=ScriptJob,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_regenerate(job_id: str, body: RegenerateRequest):
    """Re-run a job with new focus points (reuses the research)."""
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    await update_job(job_id, focus_points=body.focus_points, status="queued")
    start_job(job_id)
    return ScriptJob(**job)


@app.post(
    "/script/topics",
    response_model=TopicSuggestResponse,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_topics(body: TopicSuggestRequest):
    """Suggest 5 topics for a channel niche."""
    try:
        return TopicSuggestResponse(topics=await suggest_topics(body.niche))
    except UpstreamError as exc:
        logger.error("topic suggestion failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
