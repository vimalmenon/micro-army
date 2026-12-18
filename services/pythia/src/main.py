"""Pythia — lead oracle FastAPI app."""

import logging
from contextlib import asynccontextmanager

from config import settings
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from leads import build_stage_counts
from llm import generate
from models import (
    GenerateRequest,
    GenerateResponse,
    HealthResponse,
    LeadScoreResponse,
    LeadStateUpdate,
    StageCountsResponse,
)
from runner import run_pipeline
from store import LeadStoreError, get_lead, list_leads, update_lead_state

from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("pythia")
logger = logging.getLogger("pythia")

LEAD_STAGES = ("discovery", "contacted", "qualified", "won", "not_interested")


def count_leads_by_stage(leads) -> dict[str, int]:
    """Return WIP counts per lead stage, zero-filling the known workflow stages."""
    counts = {stage: 0 for stage in LEAD_STAGES}
    for lead in leads:
        state = getattr(lead, "state", None) or "discovery"
        counts[state] = counts.get(state, 0) + 1
    return counts


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting pythia...")
    yield
    logger.info("Shutting down pythia...")


app = FastAPI(
    title="pythia",
    description="Lead oracle — collect, score, enrich, and manage business leads",
    version="2.0.0",
    lifespan=lifespan,
)

# CORS — allow Helios admin dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://admin.completeautomate.com",
    ],
    allow_methods=["GET", "PATCH", "OPTIONS"],
    allow_headers=["Content-Type"],
    max_age=600,
)

app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse()


@app.post("/run")
async def run():
    """Manually trigger the lead pipeline."""
    stats = await run_pipeline()
    return stats


@app.post("/generate", response_model=GenerateResponse)
async def generate_text(body: GenerateRequest):
    """Generic LLM completion endpoint backed by the shared llm.generate helper."""
    try:
        text = await generate(body.prompt, system=body.system)
    except Exception as e:
        logger.warning("LLM generate failed: %s", e)
        raise HTTPException(status_code=502, detail=f"LLM generation failed: {e}")
    return GenerateResponse(text=text)


@app.get("/leads")
async def list_all_leads(limit: int = 100):
    """List all leads, newest first."""
    leads = await list_leads(limit=limit)
    return {"leads": leads, "count": len(leads)}


@app.get("/leads/stages", response_model=StageCountsResponse)
async def get_lead_stages(limit: int = 1000) -> StageCountsResponse:
    """Return StageCountsResponse from build_stage_counts; logs and degrades to an empty aggregation (200) if aggregation raises."""
    try:
        return await build_stage_counts(limit=limit)
    except Exception as exc:
        logger.error("Failed to build stage counts: %s", exc)
        return StageCountsResponse(stages=[], total=0)


@app.get("/leads/stage-count")
async def get_lead_stage_counts(limit: int = 1000):
    """Return lead WIP counts grouped by stage (reuses list_leads/Clio)."""
    try:
        leads = await list_leads(limit=limit, raise_on_error=True)
    except LeadStoreError as exc:
        logger.warning("Cannot count leads by stage: %s", exc)
        raise HTTPException(status_code=502, detail="Lead store unavailable") from exc
    counts = count_leads_by_stage(leads)
    return {"counts": counts, "total": sum(counts.values())}


@app.get("/leads/{lead_id}")
async def get_lead_by_id(lead_id: str):
    """Get a single lead by ID."""
    lead = await get_lead(lead_id)
    if not lead:
        return {"error": "Lead not found"}, 404
    return lead


@app.get("/leads/{lead_id}/score", response_model=LeadScoreResponse)
async def get_lead_score(lead_id: str):
    """Get a lead's score and factor breakdown."""
    lead = await get_lead(lead_id)
    if not lead:
        return JSONResponse(status_code=404, content={"error": "Lead not found"})
    return LeadScoreResponse(
        lead_id=lead_id,
        score=lead.score,
        factors=lead.factors,
        has_breakdown=bool(lead.factors),
    )


@app.patch("/leads/{lead_id}")
async def update_state(lead_id: str, body: LeadStateUpdate):
    """Update a lead's state (e.g. contacted, qualified, won, not_interested).
    Appends the transition to the lead's history automatically."""
    success = await update_lead_state(lead_id, body.state)
    if not success:
        return {"success": False, "error": "Lead not found or update failed"}
    return {"success": True, "lead_id": lead_id, "state": body.state}
