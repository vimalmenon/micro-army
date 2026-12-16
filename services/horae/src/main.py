import logging
from contextlib import asynccontextmanager

from audit import record_audit
from config import settings
from cron_validation import (
    build_cron_preview,
    validate_cron_expr,
    validate_target,
    validate_timezone,
)
from dispatch import record_run, run_dispatch
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from models import (
    CronJobConfig,
    CronJobListResponse,
    CronPreviewRequest,
    CronPreviewResponse,
    DispatchResponse,
    EnableRequest,
    JobUpdateRequest,
    JobUpdateResponse,
)
from registry import get_job, list_jobs, seed_registry, set_enabled, update_job
from reporting import report

from shared.correlation import CorrelationIdMiddleware
from shared.health import HealthResponse, build_health
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("horae")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting horae...")
    await seed_registry()
    yield
    logger.info("Shutting down horae...")


app = FastAPI(
    title="horae",
    description="Cron-job registry microservice",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    """Return the service health status."""
    return build_health("horae")


async def require_role(request: Request) -> None:
    """Require the configured API key when authentication is enabled."""
    key = request.headers.get("x-api-key", "")
    if settings.api_key and key != settings.api_key:
        raise HTTPException(status_code=401, detail="invalid or missing API key")


def actor(request: Request) -> str:
    """Return the mutation actor from the request headers."""
    return request.headers.get("x-actor", "elara")


@app.get("/api/v1/jobs", response_model=CronJobListResponse, tags=["jobs"])
async def jobs() -> CronJobListResponse:
    """List registered cron jobs."""
    return CronJobListResponse(
        items=[CronJobConfig(**job) for job in await list_jobs()]
    )


@app.post(
    "/api/v1/cron/preview",
    response_model=CronPreviewResponse,
    tags=["jobs"],
)
async def cron_preview(body: CronPreviewRequest) -> CronPreviewResponse:
    """Preview a cron expression without changing a job."""
    try:
        return CronPreviewResponse(**build_cron_preview(body.cron_expr, body.timezone))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get(
    "/api/v1/jobs/preview",
    response_model=CronPreviewResponse,
    tags=["jobs"],
)
async def jobs_preview(
    cron_expr: str = Query(...), timezone: str = Query("Asia/Hong_Kong")
) -> CronPreviewResponse:
    """Preview a cron expression without changing a job."""
    try:
        return CronPreviewResponse(**build_cron_preview(cron_expr, timezone))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/jobs/{name}", response_model=CronJobConfig, tags=["jobs"])
async def job(name: str) -> CronJobConfig:
    """Return one registered cron job."""
    item = await get_job(name)
    if item is None:
        raise HTTPException(status_code=404, detail="job not found")
    return CronJobConfig(**item)


@app.put(
    "/api/v1/jobs/{name}",
    dependencies=[Depends(require_role)],
    response_model=JobUpdateResponse,
    tags=["jobs"],
)
async def update(
    name: str, body: JobUpdateRequest, request: Request
) -> JobUpdateResponse:
    """Validate and update a registered cron job."""
    error = validate_cron_expr(body.cron_expr)
    if error:
        raise HTTPException(status_code=400, detail=error)

    error = validate_timezone(body.timezone)
    if error:
        raise HTTPException(status_code=400, detail=error)

    error = validate_target(body.target_type, body.target)
    if error:
        raise HTTPException(status_code=400, detail=error)

    existing = await get_job(name)
    if existing is None:
        raise HTTPException(status_code=404, detail="job not found")

    fields = {
        "cron_expr": body.cron_expr,
        "timezone": body.timezone,
        "target_type": body.target_type,
        "target": body.target,
        "reporting_medium": body.reporting_medium,
        "reporting_target": body.reporting_target,
        "enabled": body.enabled,
    }
    updated = await update_job(name, fields)
    if updated is None:
        raise HTTPException(status_code=404, detail="job not found")

    await record_audit(
        name,
        "update",
        actor(request),
        before=existing,
        after=updated,
    )
    logger.info("updated cron job %s", name)
    return JobUpdateResponse(job=CronJobConfig(**updated))


@app.patch(
    "/api/v1/jobs/{name}",
    dependencies=[Depends(require_role)],
    response_model=JobUpdateResponse,
    tags=["jobs"],
)
async def enable(
    name: str,
    body: EnableRequest,
    request: Request,
) -> JobUpdateResponse:
    """Enable or disable a registered cron job."""
    existing = await get_job(name)
    if existing is None:
        raise HTTPException(status_code=404, detail="job not found")

    updated = await set_enabled(name, body.enabled)
    if updated is None:
        raise HTTPException(status_code=404, detail="job not found")

    await record_audit(
        name,
        "enable" if body.enabled else "disable",
        actor(request),
        before=existing,
        after=updated,
    )
    logger.info("%s cron job %s", "enabled" if body.enabled else "disabled", name)
    return JobUpdateResponse(job=CronJobConfig(**updated))


@app.post(
    "/api/v1/dispatch/{job}",
    response_model=DispatchResponse,
    dependencies=[Depends(require_role)],
    tags=["dispatch"],
)
async def dispatch(job: str, request: Request) -> DispatchResponse:
    """Run a registered job and report its result."""
    item = await get_job(job)
    if item is None:
        raise HTTPException(status_code=404, detail="job not found")
    if not item.get("enabled", True):
        return DispatchResponse(job=job, status="disabled")
    try:
        result = await run_dispatch(item)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    recorded = await record_run(job, result["status"], result["duration_ms"])
    report_status = await report(
        job, item["reporting_medium"], item.get("reporting_target"), result
    )
    return DispatchResponse(
        job=job,
        status=result["status"],
        last_run_at=recorded.get("last_run_at") if recorded else None,
        last_duration_ms=result["duration_ms"],
        report_status=report_status,
        body=result["body"],
        error=result["error"],
    )
