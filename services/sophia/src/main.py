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
    BlogJob,
    BlogJobListResponse,
    BlogJobPatchRequest,
    BlogJobRequest,
    BlogRegenerateRequest,
    CreateStoryRequest,
    CreateStoryResponse,
    CreateStoryFromInputRequest,
    CreateStoryFromInputResponse,
    DecisionRequest,
    DecisionResponse,
    DigestResponse,
    DriftResponse,
    EnhanceRequest,
    EnhanceStoryRequest,
    EnhanceStoryResponse,
    HealthResponse,
    JobPatchRequest,
    NextDecisionRequest,
    NextSuggestion,
    RegenerateRequest,
    ReviseRequest,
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
from jobs import create_job, delete_job, get_job, list_jobs, update_job
from blog_jobs import (
    create_job as blog_create_job,
    delete_job as blog_delete_job,
    get_job as blog_get_job,
    list_jobs as blog_list_jobs,
    update_job as blog_update_job,
)
from blog_runner import start_job as blog_start_job
from blog_writer import (
    generate_blog_enhancement,
    generate_blog_revision,
    suggest_blog_topics,
)
from po import create_story, create_story_from_input, decide, decide_next, detect_drift, digest, enhance_story, suggest_improvements, suggest_next
from rag import answer
from runner import start_job
from script_writer import generate_enhancement, generate_revision, suggest_topics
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
    "/po/create-from-input",
    response_model=CreateStoryFromInputResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_create_story_from_input(body: CreateStoryFromInputRequest):
    """Create a new Linear story from free-form stakeholder input."""
    try:
        result = await create_story_from_input(body.input)
    except UpstreamError as exc:
        logger.error("upstream error creating story from input: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return CreateStoryFromInputResponse(**result)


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
    "/po/next-story/decision",
    response_model=DecisionResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_next_decision(body: NextDecisionRequest):
    """Apply/discard a next-story suggestion; approved moves it to Todo."""
    try:
        result = await decide_next(body.identifier, body.title, body.decision)
    except UpstreamError as exc:
        logger.error("upstream error recording next-story decision: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return DecisionResponse(**result)


@app.post(
    "/po/story/enhance",
    response_model=EnhanceStoryResponse,
    tags=["product-owner"],
    dependencies=[Depends(require_admin)],
)
async def po_enhance_story(body: EnhanceStoryRequest):
    """Enhance a backlog story's title/description via the LLM."""
    try:
        result = await enhance_story(body.identifier, body.instruction)
    except UpstreamError as exc:
        logger.error("story enhancement failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    return EnhanceStoryResponse(**result)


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


@app.delete(
    "/script/jobs/{job_id}",
    status_code=204,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_delete(job_id: str):
    """Dump/discard a script job."""
    if not await delete_job(job_id):
        raise HTTPException(status_code=404, detail="job not found")


@app.patch(
    "/script/jobs/{job_id}",
    response_model=ScriptJob,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_patch(job_id: str, body: JobPatchRequest):
    """Edit a generated script/metadata in place."""
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    updates: dict = {}
    if body.script is not None:
        updates["script"] = body.script
    meta = dict(job.get("metadata") or {})
    changed = False
    if body.title is not None:
        meta["title"] = body.title
        meta["titles"] = [body.title]
        changed = True
    if body.description is not None:
        meta["description"] = body.description
        changed = True
    if body.tags is not None:
        meta["tags"] = body.tags
        changed = True
    if changed:
        updates["metadata"] = meta
    if updates:
        await update_job(job_id, **updates)
    return ScriptJob(**job)


@app.post(
    "/script/jobs/{job_id}/revise",
    response_model=ScriptJob,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_revise(job_id: str, body: ReviseRequest):
    """Revise scope, preserving kept sections."""
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if not job.get("script"):
        raise HTTPException(status_code=400, detail="job has no script to revise")
    try:
        revised = await generate_revision(
            job["topic"],
            job["script"],
            job.get("outline", []),
            body.scope,
            body.focus_points,
            body.keep_sections,
            job.get("sources", []),
            audience=job.get("audience", "general"),
            length=job.get("length", "8-10 minutes"),
            tone=job.get("tone", "professional"),
        )
    except UpstreamError as exc:
        logger.error("script revision failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    await update_job(job_id, script=revised)
    return ScriptJob(**job)


@app.post(
    "/script/jobs/{job_id}/enhance",
    response_model=ScriptJob,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_enhance(job_id: str, body: EnhanceRequest):
    """Enhance/polish the generated script."""
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if not job.get("script"):
        raise HTTPException(status_code=400, detail="job has no script to enhance")
    try:
        enhanced = await generate_enhancement(
            job["topic"],
            job["script"],
            job.get("outline", []),
            body.instruction,
            job.get("sources", []),
            audience=job.get("audience", "general"),
            length=job.get("length", "8-10 minutes"),
            tone=job.get("tone", "professional"),
        )
    except UpstreamError as exc:
        logger.error("script enhancement failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    await update_job(job_id, script=enhanced)
    return ScriptJob(**job)


@app.post(
    "/script/jobs/{job_id}/done",
    response_model=ScriptJob,
    tags=["youtube"],
    dependencies=[Depends(require_admin)],
)
async def script_mark_done(job_id: str):
    """Mark a script done (user-finalized)."""
    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    await update_job(job_id, status="done")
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


# ─── Blog Writer ────────────────────────────────


@app.post(
    "/blog/jobs",
    response_model=BlogJob,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_submit(body: BlogJobRequest):
    """Submit a blog post job (research -> outline -> post -> metadata)."""
    job = await blog_create_job(
        body.topic,
        body.scope,
        audience=body.audience,
        length=body.length,
        tone=body.tone,
    )
    blog_start_job(job["id"])
    return BlogJob(**job)


@app.get(
    "/blog/jobs",
    response_model=BlogJobListResponse,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_list():
    """List all blog jobs."""
    return BlogJobListResponse(jobs=[BlogJob(**j) for j in await blog_list_jobs()])


@app.get(
    "/blog/jobs/{job_id}",
    response_model=BlogJob,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_get(job_id: str):
    """Get one blog job by id."""
    job = await blog_get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return BlogJob(**job)


@app.post(
    "/blog/jobs/{job_id}/regenerate",
    response_model=BlogJob,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_regenerate(job_id: str, body: BlogRegenerateRequest):
    """Re-run a job with a new scope (reuses the research)."""
    job = await blog_get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    await blog_update_job(job_id, scope=body.scope, status="queued")
    blog_start_job(job_id)
    return BlogJob(**job)


@app.delete(
    "/blog/jobs/{job_id}",
    status_code=204,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_delete(job_id: str):
    """Dump/discard a blog job."""
    if not await blog_delete_job(job_id):
        raise HTTPException(status_code=404, detail="job not found")


@app.patch(
    "/blog/jobs/{job_id}",
    response_model=BlogJob,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_patch(job_id: str, body: BlogJobPatchRequest):
    """Edit a generated post/metadata in place."""
    job = await blog_get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    updates: dict = {}
    if body.post is not None:
        updates["post"] = body.post
    meta = dict(job.get("metadata") or {})
    changed = False
    if body.title is not None:
        meta["title"] = body.title
        meta["titles"] = [body.title]
        changed = True
    if body.description is not None:
        meta["description"] = body.description
        changed = True
    if body.tags is not None:
        meta["tags"] = body.tags
        changed = True
    if changed:
        updates["metadata"] = meta
    if updates:
        await blog_update_job(job_id, **updates)
    return BlogJob(**job)


@app.post(
    "/blog/jobs/{job_id}/revise",
    response_model=BlogJob,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_revise(job_id: str, body: ReviseRequest):
    """Revise the scope, preserving kept sections."""
    job = await blog_get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if not job.get("post"):
        raise HTTPException(status_code=400, detail="job has no post to revise")
    try:
        revised = await generate_blog_revision(
            job["topic"],
            job["post"],
            job.get("outline", []),
            body.scope,
            body.keep_sections,
            job.get("sources", []),
            audience=job.get("audience", "general"),
            length=job.get("length", "800-1200 words"),
            tone=job.get("tone", "professional"),
        )
    except UpstreamError as exc:
        logger.error("blog revision failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    await blog_update_job(job_id, post=revised)
    return BlogJob(**job)


@app.post(
    "/blog/jobs/{job_id}/enhance",
    response_model=BlogJob,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_enhance(job_id: str, body: EnhanceRequest):
    """Enhance/polish the generated post."""
    job = await blog_get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if not job.get("post"):
        raise HTTPException(status_code=400, detail="job has no post to enhance")
    try:
        enhanced = await generate_blog_enhancement(
            job["topic"],
            job["post"],
            job.get("outline", []),
            body.instruction,
            job.get("sources", []),
            audience=job.get("audience", "general"),
            length=job.get("length", "800-1200 words"),
            tone=job.get("tone", "professional"),
        )
    except UpstreamError as exc:
        logger.error("blog enhancement failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
    await blog_update_job(job_id, post=enhanced)
    return BlogJob(**job)


@app.post(
    "/blog/jobs/{job_id}/done",
    response_model=BlogJob,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_mark_done(job_id: str):
    """Mark a blog post done (user-finalized)."""
    job = await blog_get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    await blog_update_job(job_id, status="done")
    return BlogJob(**job)


@app.post(
    "/blog/topics",
    response_model=TopicSuggestResponse,
    tags=["blog"],
    dependencies=[Depends(require_admin)],
)
async def blog_topics(body: TopicSuggestRequest):
    """Suggest 5 blog post topics for a niche."""
    try:
        return TopicSuggestResponse(topics=await suggest_blog_topics(body.niche))
    except UpstreamError as exc:
        logger.error("blog topic suggestion failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))
