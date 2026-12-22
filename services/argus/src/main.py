"""Argus — screenshot library service (images in Atlas S3, metadata in Clio)."""

import logging
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from atlas_client import image_url, upload_image
from capture_jobs import (
    capture_job_name,
    create_capture_job,
    get_capture_job,
    parse_capture_job_status,
)
from config import settings
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from models import (
    CaptureStatusResponse,
    DeleteResponse,
    HealthResponse,
    MatrixCaptureRequest,
    MatrixCaptureResponse,
    ScreenshotListResponse,
    ScreenshotRecord,
    ScreenshotSuggestion,
    ScreenshotSuggestionsResponse,
    UploadRequest,
    ViewportCoverageResponse,
    ViewportMatrixResponse,
    ViewportSpec,
)
from store import (
    delete_screenshot,
    get_screenshot,
    get_screenshot_suggestions,
    list_screenshots,
    save_screenshot,
    update_screenshot,
)
from suggestion_trigger import trigger_capture_suggestions
from viewport_coverage import compute_viewport_coverage
from viewports import expand_viewport_matrix, normalize_profile, website_for_profile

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


async def _persist_capture_fields(item: dict, fields: dict) -> dict:
    updated = await update_screenshot(item["id"], fields)
    return {**item, **fields, **(updated or {})}


def _capture_has_uploaded_image(item: dict) -> bool:
    return bool(item.get("url") and item.get("s3_key"))


async def sync_capture_status(item: dict) -> dict:
    if item.get("capture_status") not in {"pending", "running"} or not item.get(
        "source_url"
    ):
        return item

    try:
        job = await get_capture_job(item["id"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to read capture job for %s: %s", item["id"], exc)
        return item

    parsed = parse_capture_job_status(job)
    state = parsed["state"]
    if state == "running":
        fields = {"capture_status": "running"}
    elif state in {"failed", "succeeded", "missing"} and _capture_has_uploaded_image(
        item
    ):
        fields = {"capture_status": "done", "capture_error": None}
    elif state == "failed":
        fields = {
            "capture_status": "failed",
            "capture_error": parsed.get("error") or "capture job failed",
        }
    elif state == "succeeded":
        fields = {
            "capture_status": "failed",
            "capture_error": "capture job completed without uploading an image",
        }
    elif state == "missing":
        fields = {
            "capture_status": "failed",
            "capture_error": "capture job not found",
        }
    else:
        return item

    if all(item.get(key) == value for key, value in fields.items()):
        return item
    return await _persist_capture_fields(item, fields)


def _capture_status_response(item: dict) -> CaptureStatusResponse:
    return CaptureStatusResponse(
        screenshot_id=str(item.get("id") or ""),
        capture_status=item.get("capture_status"),
        capture_error=item.get("capture_error"),
        capture_job=item.get("capture_job"),
        scene=item.get("scene") or "",
        website=item.get("website") or "",
        viewport=item.get("viewport") or "",
        scope=item.get("scope") or "",
        url=item.get("url"),
        source_url=item.get("source_url"),
    )


def _normalize_suggestions(items) -> list[ScreenshotSuggestion]:
    result = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "")
        description = str(raw.get("description") or "")
        if not (title or description):
            continue
        severity = raw.get("severity")
        if severity not in ("high", "medium", "low"):
            severity = "medium"
        result.append(
            ScreenshotSuggestion(
                title=title,
                description=description,
                severity=severity,
                component=str(raw.get("component") or ""),
                standard=str(raw.get("standard") or ""),
            )
        )
    return result


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


async def _queue_capture_suggestions(
    background_tasks: BackgroundTasks | None, screenshot_id: str
) -> None:
    try:
        if background_tasks is not None:
            background_tasks.add_task(trigger_capture_suggestions, screenshot_id)
        else:
            await trigger_capture_suggestions(screenshot_id)
    except Exception as exc:
        logger.warning(
            "could not queue capture suggestions for %s: %s", screenshot_id, exc
        )


@app.post("/upload", response_model=ScreenshotRecord, tags=["screenshots"])
async def upload(
    body: UploadRequest, request: Request, background_tasks: BackgroundTasks = None
):
    """Add a screenshot: upload an image (base64) or reference a URL, with scene + website tags."""
    ip = _client_ip(request)
    if _rate_limited(ip):
        raise HTTPException(
            status_code=429, detail="Too many uploads. Try again later."
        )

    url_ref = (body.url or "").strip() or None
    if not body.data and not url_ref:
        raise HTTPException(
            status_code=400, detail="provide either data (base64 image) or url"
        )

    name = (body.name or "").strip() or (
        f"{uuid.uuid4().hex[:12]}.png" if body.data else uuid.uuid4().hex[:12]
    )

    tags = {
        "scene": body.scene.strip(),
        "website": body.website.strip(),
        "viewport": body.viewport,
        "scope": body.scope,
    }
    if body.data:
        try:
            s3_key = await upload_image(body.data, name, key=body.key)
            link = image_url(s3_key, body.key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception:  # noqa: BLE001
            raise HTTPException(status_code=502, detail="failed to store image")

        screenshot_id = (body.screenshot_id or "").strip() or None
        capture_fields = {}
        record = None
        if screenshot_id:
            updated = await update_screenshot(
                screenshot_id,
                {
                    "s3_key": s3_key,
                    "url": link,
                    "capture_status": "done",
                    "capture_error": None,
                },
            )
            # Clio can upsert a partial item when the reference was not saved.
            if updated is not None and "created_at" in updated:
                record = {**updated, "capture_error": None}
            else:
                capture_fields = {
                    "screenshot_id": screenshot_id,
                    "capture_status": "done",
                    "capture_job": capture_job_name(screenshot_id),
                }
        if record is None:
            record = await save_screenshot(
                name=name,
                s3_key=s3_key,
                url=link,
                source_url=url_ref,
                **tags,
                **capture_fields,
            )
        response = ScreenshotRecord(**record)
        if screenshot_id:
            await _queue_capture_suggestions(background_tasks, screenshot_id)
        return response

    assert url_ref is not None
    screenshot_id = uuid.uuid4().hex[:12]
    record = await save_screenshot(
        name=name,
        s3_key=None,
        url=None,
        source_url=url_ref,
        screenshot_id=screenshot_id,
        capture_status="pending",
        capture_job=capture_job_name(screenshot_id),
        **tags,
    )
    try:
        await create_capture_job(screenshot_id, url_ref, **tags)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "failed to create capture job for screenshot %s: %s", screenshot_id, exc
        )
        record = await _persist_capture_fields(
            record,
            {
                "capture_status": "failed",
                "capture_error": str(exc) or type(exc).__name__,
            },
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


async def capture_screen_matrix(
    profile: str,
    url: str,
    *,
    scene: str = "",
    scope: str = "",
    website: str = "",
    screen_id: str = "",
) -> list[dict]:
    """Create one pending capture record and one capture Job per profile viewport."""
    url_ref = (url or "").strip()
    if not url_ref:
        raise ValueError("url is required")
    canonical = normalize_profile(profile)
    target_website = (website or "").strip() or website_for_profile(canonical)
    label = (scene or screen_id or "").strip()
    matrix = expand_viewport_matrix(canonical)
    records = []
    for spec in matrix:
        shot_id = uuid.uuid4().hex[:12]
        record = await save_screenshot(
            name=f"{shot_id}.png",
            scene=label,
            website=target_website,
            source_url=url_ref,
            viewport=spec["name"],
            scope=scope,
            screenshot_id=shot_id,
            capture_status="pending",
            capture_job=capture_job_name(shot_id),
        )
        try:
            await create_capture_job(
                shot_id,
                url_ref,
                scene=label,
                website=target_website,
                viewport=spec["name"],
                scope=scope,
                viewport_width=spec["width"],
                viewport_height=spec["height"],
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "failed to create capture job for screenshot %s (%s): %s",
                shot_id,
                spec["name"],
                exc,
            )
            record = await _persist_capture_fields(
                record,
                {
                    "capture_status": "failed",
                    "capture_error": str(exc) or type(exc).__name__,
                },
            )
        records.append(record)
    return records


async def _matrix_capture_response(
    profile: str, body: MatrixCaptureRequest, *, screen_id: str = ""
) -> MatrixCaptureResponse:
    canonical = normalize_profile(profile)
    try:
        matrix = expand_viewport_matrix(canonical)
        label = (body.screen or body.scene or screen_id or "").strip()
        records = await capture_screen_matrix(
            canonical,
            body.url,
            scene=body.scene or screen_id,
            scope=body.scope,
            website=body.website,
            screen_id=screen_id or body.screen,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return MatrixCaptureResponse(
        profile=canonical,
        viewports=[ViewportSpec(**item) for item in matrix],
        screen=label or body.url.strip(),
        source_url=body.url.strip(),
        items=[ScreenshotRecord(**item) for item in records],
    )


@app.get(
    "/profiles/{profile}/viewports",
    response_model=ViewportMatrixResponse,
    tags=["screens"],
)
async def profile_viewports_endpoint(profile: str):
    """Return the expanded viewport matrix for a profile."""
    try:
        matrix = expand_viewport_matrix(profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ViewportMatrixResponse(
        profile=normalize_profile(profile),
        viewports=[ViewportSpec(**item) for item in matrix],
        viewport_names=[item["name"] for item in matrix],
    )


@app.get(
    "/profiles/{profile}/coverage",
    response_model=ViewportCoverageResponse,
    tags=["screens"],
)
@app.get(
    "/coverage/{profile}",
    response_model=ViewportCoverageResponse,
    tags=["screens"],
)
async def profile_coverage_endpoint(profile: str):
    """Return deterministic screens x viewports coverage for a profile."""
    captures = await list_screenshots()
    try:
        report = compute_viewport_coverage(captures, profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ViewportCoverageResponse(**report)


@app.post(
    "/profiles/{profile}/captures",
    response_model=MatrixCaptureResponse,
    tags=["screens"],
)
async def capture_profile_matrix_endpoint(profile: str, body: MatrixCaptureRequest):
    """Create capture records and Jobs for every viewport in the profile matrix."""
    return await _matrix_capture_response(profile, body)


@app.post(
    "/profiles/{profile}/screens/{screen_id}/captures",
    response_model=MatrixCaptureResponse,
    tags=["screens"],
)
async def capture_profile_screen_matrix_endpoint(
    profile: str, screen_id: str, body: MatrixCaptureRequest
):
    """Create matrix captures for one named screen under a profile."""
    return await _matrix_capture_response(profile, body, screen_id=screen_id)


@app.get(
    "/screenshots/{screenshot_id}",
    response_model=ScreenshotRecord,
    tags=["screenshots"],
)
async def screenshot(screenshot_id: str):
    item = await get_screenshot(screenshot_id)
    if item is None:
        raise HTTPException(status_code=404, detail="screenshot not found")
    return ScreenshotRecord(**(await sync_capture_status(item)))


@app.get(
    "/screenshots/{screenshot_id}/capture-status",
    response_model=CaptureStatusResponse,
    tags=["screenshots"],
)
async def capture_status_endpoint(screenshot_id: str):
    """Return current capture state and screen context for a screenshot."""
    item = await get_screenshot(screenshot_id)
    if item is None:
        raise HTTPException(status_code=404, detail="screenshot not found")
    item = await sync_capture_status(item)
    return _capture_status_response(item)


@app.get(
    "/screenshots/{screenshot_id}/suggestions",
    response_model=ScreenshotSuggestionsResponse,
    tags=["screenshots"],
)
async def screenshot_suggestions_endpoint(screenshot_id: str):
    """Return persisted UI/UX suggestions, screen context, and current capture state."""
    item = await get_screenshot(screenshot_id)
    if item is None:
        raise HTTPException(status_code=404, detail="screenshot not found")
    item = await sync_capture_status(item)
    stored = await get_screenshot_suggestions(screenshot_id)
    if stored is None:
        suggestions = []
        capture_state = item.get("capture_status")
        status = "pending" if capture_state in {"pending", "running"} else "none"
        error = None
        warnings = []
        standards_article = "design-standards"
        generated_at = None
    else:
        suggestions = _normalize_suggestions(stored.get("suggestions"))
        status = str(stored.get("status") or "done")
        error = stored.get("error") or None
        warnings = [str(w) for w in (stored.get("warnings") or [])]
        standards_article = str(stored.get("standards_article") or "design-standards")
        generated_at = stored.get("generated_at")
    return ScreenshotSuggestionsResponse(
        screenshot_id=screenshot_id,
        status=status,
        suggestions=suggestions,
        error=error,
        warnings=warnings,
        standards_article=standards_article,
        generated_at=generated_at,
        scene=item.get("scene") or "",
        website=item.get("website") or "",
        viewport=item.get("viewport") or "",
        scope=item.get("scope") or "",
        url=item.get("url"),
        source_url=item.get("source_url"),
        capture_status=item.get("capture_status"),
        capture_error=item.get("capture_error"),
        capture_job=item.get("capture_job"),
    )


@app.delete(
    "/screenshots/{screenshot_id}", response_model=DeleteResponse, tags=["screenshots"]
)
async def delete_screenshot_endpoint(screenshot_id: str):
    """Delete a screenshot record (and its S3 image)."""
    deleted = await delete_screenshot(screenshot_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="screenshot not found")
    return DeleteResponse(deleted=True)
