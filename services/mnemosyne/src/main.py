import asyncio
import inspect
import logging
import sqlite3
import uuid
from collections.abc import AsyncIterator, Iterable, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import auth
import httpx
import service
from backup import get_backup_status
from config import settings
from db import get_connection, init_db, readyz_ping, table_counts, wal_mode
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from models import (
    BACKLOG_SNAPSHOT_APP,
    BACKLOG_SNAPSHOT_ID,
    ActivityResponse,
    AssigneeUpdateRequest,
    AuditEntryResponse,
    AuditListResponse,
    BackupStatus,
    CommentCreateRequest,
    CommentListResponse,
    CommentResponse,
    ComplianceReport,
    CreateIssueResponse,
    DeleteIssueResponse,
    HealthResponse,
    ImportRequest,
    ImportResponse,
    IssueCreateRequest,
    IssueListResponse,
    IssueResponse,
    IssueUpdateRequest,
    LabelAddRequest,
    PriorityUpdateRequest,
    QAReviewRequest,
    QAReviewResponse,
    StateUpdateRequest,
    TableCounts,
    UserResponse,
    UXReviewRequest,
    UXReviewResponse,
    UXReviewStatusResponse,
    build_backlog_snapshot_item,
    find_orphan_stories,
)

from shared.correlation import CorrelationIdMiddleware, correlation_headers
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("mnemosyne")
logger = logging.getLogger(__name__)

_READYZ_TIMEOUT_SECONDS = 0.8
_READYZ_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="readyz")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("Starting mnemosyne...")
    if settings.store_backend == "dynamo":
        logger.info("Using DynamoDB store table=%s", settings.dynamo_table_name)
    elif settings.store_backend == "postgres":
        import pg_store

        pg_store.init_schema()
        logger.info("Using Postgres store")
    else:
        init_db()
    yield
    logger.info("Shutting down mnemosyne...")


app = FastAPI(
    title="mnemosyne",
    description="NFS-backed issue store (SQLite) microservice",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


@app.get("/compliance", response_model=ComplianceReport, tags=["system"])
async def compliance() -> ComplianceReport:
    """Return story-structure compliance counts."""
    return await build_compliance_report()


async def put_item(app: str, id_: str, **fields) -> dict:
    """Upsert a Clio KV item by app+id."""
    item = {"app": app, "id": id_, **fields}
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.warning("clio put item returned %s", resp.status_code)
        raise RuntimeError(f"clio put item returned {resp.status_code}")
    return resp.json().get("item", item)


async def persist_backlog_snapshot(
    backlog: list[dict] | None = None, *, created_at: str | None = None
) -> dict | None:
    """Persist the focus-first backlog snapshot to Clio KV (fail-soft)."""
    item = build_backlog_snapshot_item(backlog, created_at=created_at)
    fields = {key: value for key, value in item.items() if key not in ("app", "id")}
    try:
        summary = await put_item(item["app"], item["id"], **fields)
    except Exception as exc:  # noqa: BLE001 — KV failure must not break refresh
        logger.error("failed to persist backlog snapshot: %s", exc)
        return None
    logger.info("persisted backlog snapshot with %d items", len(item["backlog"]))
    return summary


async def refresh_backlog_snapshot(
    backlog: list[dict] | None = None, *, created_at: str | None = None
) -> list[dict]:
    """Return the computed backlog even when the KV snapshot write fails."""
    rows = list(backlog or [])
    await persist_backlog_snapshot(rows, created_at=created_at)
    return rows


STORY_APP = "story"


async def query_items(app: str, id_prefix: str | None = None) -> list[dict]:
    """Query Clio KV items by app partition and optional id prefix."""
    values: dict[str, str] = {":app": app}
    expression = "app = :app"
    if id_prefix:
        expression += " AND begins_with(id, :prefix)"
        values[":prefix"] = id_prefix
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/query"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={
                "key_condition_expression": expression,
                "expression_attr_values": values,
            },
            headers=correlation_headers(),
        )
    if resp.status_code != 200:
        raise RuntimeError(f"clio query items returned {resp.status_code}")
    data = resp.json()
    items = data.get("items") if isinstance(data, dict) else None
    return (
        [item for item in items if isinstance(item, dict)]
        if isinstance(items, list)
        else []
    )


def _story_id(story: dict) -> str:
    return str(story.get("identifier") or story.get("id") or "")


def _has_criteria(story: dict) -> bool:
    value = story.get("acceptance_criteria")
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(str(item).strip() for item in value)
    return False


async def build_compliance_report() -> ComplianceReport:
    """Count stories missing acceptance criteria and unparented stories."""
    try:
        items = await query_items(STORY_APP)
    except Exception as exc:  # noqa: BLE001 — Clio failures must not break compliance
        logger.error("failed to query Clio stories for compliance report: %s", exc)
        return ComplianceReport(missing_acceptance_criteria=0, unparented_stories=0)
    parent_ids = {
        str(item.get("parent"))
        for item in items
        if isinstance(item, dict) and str(item.get("parent") or "").strip()
    }
    missing = 0
    unparented = 0
    for story in items:
        if not isinstance(story, dict):
            continue
        if not _has_criteria(story):
            missing += 1
        story_id = _story_id(story)
        has_parent = bool(str(story.get("parent") or "").strip())
        if not has_parent and story_id not in parent_ids:
            unparented += 1
    return ComplianceReport(
        missing_acceptance_criteria=missing, unparented_stories=unparented
    )


async def build_orphan_stories() -> list[dict]:
    """Return orphan stories from the story store (no parent/wrapper), or [] on error."""
    try:
        items = await query_items(STORY_APP)
    except Exception as exc:  # noqa: BLE001 — Clio failures must not break callers
        logger.error("failed to query Clio stories for orphan detection: %s", exc)
        return []
    return find_orphan_stories(items)


async def link_orphans_to_wrapper(
    wrapper_id: str,
    orphan_ids: Iterable[str] | None,
    store: object,
) -> int:
    """Link orphan story records to ``wrapper_id`` in ``store``, fail-soft.

    ``store`` may be a mutable mapping of story-id -> story record (records are
    updated in place with ``wrapper_id``, ``parent``, ``linked_at`` and an ISO
    ``updated_at`` timestamp) or a client object exposing an async/sync
    ``put_item(record)`` writer. Each orphan whose record is already linked to
    the same wrapper is skipped. Per-orphan store failures are logged with
    ``logger.error`` and skipped so this helper never raises out of store
    errors; the return value is the number of orphan links written.
    """
    wrapper_text = str(wrapper_id or "").strip()
    if not wrapper_text:
        logger.error("failed to link orphans: empty wrapper id")
        return 0

    try:
        raw_ids = (
            [orphan_ids] if isinstance(orphan_ids, str) else list(orphan_ids or [])
        )
        candidate_ids = list(
            dict.fromkeys(
                str(item).strip()
                for item in raw_ids
                if str(item).strip() and str(item).strip() != wrapper_text
            )
        )
    except Exception as exc:  # noqa: BLE001 — malformed input must fail soft
        logger.error("failed to link orphans to wrapper %s: %s", wrapper_text, exc)
        return 0

    linked = 0
    now = datetime.now(timezone.utc).isoformat()
    for orphan_id in candidate_ids:
        try:
            if isinstance(store, MutableMapping):
                record = store.get(orphan_id)
                if not isinstance(record, dict):
                    raise KeyError(f"story record {orphan_id} not found")
                if (
                    str(record.get("wrapper_id") or "").strip() == wrapper_text
                    and str(record.get("parent") or "").strip() == wrapper_text
                ):
                    logger.debug(
                        "orphan %s already linked to wrapper %s",
                        orphan_id,
                        wrapper_text,
                    )
                    continue
                record["wrapper_id"] = wrapper_text
                record["parent"] = wrapper_text
                record["linked_at"] = now
                record["updated_at"] = now
            else:
                record = {
                    "app": STORY_APP,
                    "id": orphan_id,
                    "identifier": orphan_id,
                    "parent": wrapper_text,
                    "wrapper_id": wrapper_text,
                    "linked_at": now,
                    "updated_at": now,
                }
                put_item_writer = getattr(store, "put_item", None)
                if not callable(put_item_writer):
                    raise AttributeError("store does not provide put_item")
                result = put_item_writer(record)
                if inspect.isawaitable(result):
                    await result
        except Exception as exc:  # noqa: BLE001 — store failures must not raise
            logger.error(
                "failed to link orphan %s to wrapper %s: %s",
                orphan_id,
                wrapper_text,
                exc,
            )
            continue
        linked += 1
        logger.info("linked orphan %s to wrapper %s", orphan_id, wrapper_text)
    return linked


def _dynamo_readyz_ping() -> None:
    """Probe the DynamoDB table with a lightweight DescribeTable call."""
    import dynamo_store

    response = dynamo_store.get_client().describe_table(
        TableName=settings.dynamo_table_name
    )
    status = response.get("Table", {}).get("TableStatus")
    if status != "ACTIVE":
        raise RuntimeError(f"DynamoDB table {settings.dynamo_table_name} is {status}")


def _postgres_readyz_ping() -> None:
    import pg_store

    pg_store.readyz_ping()


@app.get("/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    if settings.store_backend == "dynamo":
        try:
            import dynamo_store

            counts = dynamo_store.get_table_counts()
        except Exception as exc:
            logger.error("DynamoDB health probe failed: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=503, detail="dynamodb health probe failed"
            ) from exc
        return HealthResponse(
            service="mnemosyne",
            status="ok",
            sqlite_path="dynamodb",
            wal_mode="dynamo",
            counts=TableCounts(**counts),
        )
    if settings.store_backend == "postgres":
        import pg_store

        try:
            counts = pg_store.table_counts()
        except Exception as exc:
            logger.error("Postgres health probe failed: %s", exc, exc_info=True)
            raise HTTPException(
                status_code=503, detail="postgres health probe failed"
            ) from exc
        return HealthResponse(
            service="mnemosyne",
            status="ok",
            sqlite_path="postgres",
            wal_mode="postgres",
            counts=TableCounts(**counts),
        )
    conn = get_connection()
    try:
        return HealthResponse(
            service="mnemosyne",
            status="ok",
            sqlite_path=settings.db_path,
            wal_mode=wal_mode(conn),
            counts=TableCounts(**table_counts(conn)),
        )
    finally:
        conn.close()


@app.get("/livez", tags=["system"])
async def livez() -> dict[str, str]:
    """Liveness probe endpoint that does not touch SQLite."""
    return {"status": "ok"}


@app.get("/readyz", tags=["system"])
async def readyz() -> dict[str, str]:
    """Run the store ping off the event loop and outside the shared sync pool.

    Wait at most 0.8 seconds on the dedicated executor so an NFS lock or
    checkpoint stall yields a fast 503 instead of a multi-second queue stall.
    """
    loop = asyncio.get_running_loop()
    if settings.store_backend == "dynamo":
        probe, label = _dynamo_readyz_ping, "dynamodb"
    elif settings.store_backend == "postgres":
        probe, label = _postgres_readyz_ping, "postgres"
    else:
        probe, label = readyz_ping, "sqlite"
    try:
        await asyncio.wait_for(
            loop.run_in_executor(_READYZ_EXECUTOR, probe),
            timeout=_READYZ_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError as exc:
        logger.warning(
            "readyz %s probe timed out after %.1fs",
            label,
            _READYZ_TIMEOUT_SECONDS,
        )
        raise HTTPException(status_code=503, detail=f"{label} probe timed out") from exc
    except sqlite3.Error as exc:
        logger.warning("readyz sqlite probe failed: %s", exc)
        raise HTTPException(status_code=503, detail="sqlite probe failed") from exc
    except Exception as exc:
        logger.warning("readyz %s probe failed: %s", label, exc)
        raise HTTPException(status_code=503, detail=f"{label} probe failed") from exc
    return {"status": "ok"}


@app.get(
    "/api/v1/backups/status",
    response_model=BackupStatus,
    dependencies=[Depends(auth.require_api_key)],
)
def backup_status() -> BackupStatus:
    return BackupStatus(
        **get_backup_status(settings.backup_dir, settings.backup_max_age_hours)
    )


def _http_error(exc: ValueError) -> HTTPException:
    if isinstance(exc, service.StateConflictError):
        return HTTPException(409, str(exc))
    status_code = 404 if "not found" in str(exc) else 422
    return HTTPException(status_code, str(exc))


@app.post(
    "/api/v1/issues",
    response_model=CreateIssueResponse,
    status_code=201,
    dependencies=[Depends(auth.require_api_key)],
)
async def create_issue(
    body: IssueCreateRequest, request: Request
) -> CreateIssueResponse:
    try:
        service.validate_profile_labels(body.labels)
        result = service.create_issue(
            body.title,
            body.description,
            body.priority,
            body.parent_id,
            actor=auth.actor(request),
            labels=body.labels,
        )
    except HTTPException as exc:
        logger.error("create_issue profile label validation failed: %s", exc.detail)
        raise
    except ValueError as exc:
        raise _http_error(exc) from exc
    return CreateIssueResponse(**result)


@app.post(
    "/api/v1/issues/import",
    response_model=ImportResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def import_issues(body: ImportRequest) -> ImportResponse:
    try:
        result = service.import_issues([i.model_dump() for i in body.issues])
    except ValueError as exc:
        raise _http_error(exc) from exc
    return ImportResponse(**result)


@app.get(
    "/api/v1/issues",
    response_model=IssueListResponse,
    response_model_exclude_unset=True,
    dependencies=[Depends(auth.require_api_key)],
)
def list_issues(
    state: str | None = None,
    limit: int = Query(default=50, ge=1, le=10000),
    offset: int = Query(default=0, ge=0),
    cursor: str | None = None,
    label: str | None = None,
    compact: bool = False,
) -> IssueListResponse:
    filters = {
        key: value
        for key, value in (("cursor", cursor), ("label", label))
        if value is not None
    }
    try:
        if compact:
            data = service.list_issues(state, limit, offset, **filters, compact=True)
        else:
            data = service.list_issues(state, limit, offset, **filters)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return IssueListResponse(
        items=[IssueResponse(**issue) for issue in data["items"]],
        total=data["total"],
        next_cursor=data["next_cursor"],
    )


@app.get(
    "/api/v1/issues/{identifier}",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def get_issue(identifier: str) -> IssueResponse:
    issue = service.get_issue(identifier)
    if issue is None:
        raise HTTPException(404, "issue not found")
    return IssueResponse(**issue)


@app.patch(
    "/api/v1/issues/{identifier}",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def update_issue(
    identifier: str, body: IssueUpdateRequest, request: Request
) -> IssueResponse:
    try:
        service.update_issue(
            identifier,
            **body.model_dump(),
            caller=auth.actor(request),
            source="x-api-key",
        )
    except ValueError as exc:
        raise _http_error(exc) from exc

    return IssueResponse(**service.get_issue(identifier))


@app.post(
    "/api/v1/issues/{identifier}/state",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def update_state(
    identifier: str,
    body: StateUpdateRequest,
    request: Request,
) -> IssueResponse:
    try:
        service.update_state(
            identifier,
            body.state,
            auth.actor(request),
            expected_state=body.expected_state,
            expected_revision=body.expected_revision,
        )
    except ValueError as exc:
        raise _http_error(exc) from exc

    return IssueResponse(**service.get_issue(identifier))


@app.post(
    "/api/v1/issues/{identifier}/qa-review",
    response_model=QAReviewResponse,
    dependencies=[Depends(auth.require_api_key), Depends(auth.require_qa_api_key)],
)
def record_qa_review(
    identifier: str, body: QAReviewRequest, request: Request
) -> QAReviewResponse:
    reviewer = body.reviewer or auth.actor(request)
    try:
        result = service.record_qa_review(
            identifier,
            body.verdict,
            body.findings,
            body.evidence,
            reviewer,
            submission_token=body.submission_token,
        )
    except ValueError as exc:
        raise _http_error(exc) from exc
    return QAReviewResponse(**result)


@app.post(
    "/api/v1/issues/{identifier}/priority",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def update_priority(
    identifier: str,
    body: PriorityUpdateRequest,
    request: Request,
) -> IssueResponse:
    try:
        service.update_priority(identifier, body.priority, auth.actor(request))
    except ValueError as exc:
        raise _http_error(exc) from exc

    return IssueResponse(**service.get_issue(identifier))


@app.delete(
    "/api/v1/issues/{identifier}",
    response_model=DeleteIssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def delete_issue(identifier: str) -> DeleteIssueResponse:
    try:
        return DeleteIssueResponse(**service.delete_issue(identifier))
    except ValueError as exc:
        if str(exc) == "issue not found":
            return DeleteIssueResponse(identifier=identifier, deleted=False)
        raise _http_error(exc) from exc


@app.post(
    "/api/v1/issues/{identifier}/assignee",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def update_assignee(
    identifier: str,
    body: AssigneeUpdateRequest,
    request: Request,
) -> IssueResponse:
    try:
        service.update_assignee(
            identifier,
            body.email,
            auth.actor(request),
        )
    except ValueError as exc:
        raise _http_error(exc) from exc

    return IssueResponse(**service.get_issue(identifier))


@app.get(
    "/api/v1/issues/{identifier}/comments",
    response_model=CommentListResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def list_comments(identifier: str) -> CommentListResponse:
    try:
        activity = service.get_activity(identifier)
    except ValueError as exc:
        raise _http_error(exc) from exc

    comments = activity["comments"]
    return CommentListResponse(
        items=comments, total=len(comments), revision=activity["revision"]
    )


@app.get(
    "/api/v1/issues/{identifier}/activity",
    response_model=ActivityResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def get_activity(identifier: str) -> ActivityResponse:
    try:
        return ActivityResponse(**service.get_activity(identifier))
    except ValueError as exc:
        raise _http_error(exc) from exc


@app.post(
    "/api/v1/issues/{identifier}/comments",
    response_model=CommentResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def add_comment(
    identifier: str, body: CommentCreateRequest, request: Request
) -> CommentResponse:
    author = auth.actor(request) if body.author is None else body.author
    try:
        comment = service.add_comment(identifier, body.body, author)
    except ValueError as exc:
        raise _http_error(exc) from exc

    return CommentResponse(**comment)


@app.post(
    "/api/v1/issues/{identifier}/labels",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def add_label(
    identifier: str, body: LabelAddRequest, request: Request
) -> IssueResponse:
    try:
        service.add_label(identifier, body.label, auth.actor(request))
    except ValueError as exc:
        raise _http_error(exc) from exc

    return get_issue(identifier)


@app.delete(
    "/api/v1/issues/{identifier}/labels/{label}",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def remove_label(identifier: str, label: str, request: Request) -> IssueResponse:
    try:
        service.remove_label(identifier, label, auth.actor(request))
    except ValueError as exc:
        raise _http_error(exc) from exc

    return get_issue(identifier)


@app.get(
    "/api/v1/users/by-email",
    response_model=UserResponse,
    dependencies=[Depends(auth.require_api_key)],
)
def find_user_by_email(email: str) -> UserResponse:
    user = service.find_user_by_email(email)
    if user is None:
        raise HTTPException(404, "user not found")
    return UserResponse(**user)


@app.get(
    "/api/v1/issues/{identifier}/audit",
    response_model=AuditListResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def list_governance_audit(
    identifier: str,
    actor: str | None = None,
    limit: int = 50,
) -> AuditListResponse:
    """List governance audit entries for a story (newest-first, limit 50)."""
    import governance_audit

    entries = await governance_audit.list_audit_entries(
        story_id=identifier,
        actor=actor,
        limit=limit,
    )
    return AuditListResponse(
        items=[AuditEntryResponse(**entry) for entry in entries],
        total=len(entries),
    )


# ---------------------------------------------------------------------------
# UX Review endpoints (COM-5)
# ---------------------------------------------------------------------------

# In-memory store for review status: review_id -> {status, results, error, ...}
_ux_review_store: dict[str, dict] = {}


async def _process_ux_review(
    review_id: str,
    story_id: str,
    images_b64: list[str],
    context: str,
) -> None:
    """Background task: call vision model with pre-fetched images, store results."""
    from utils.vision import build_ux_review_prompt, call_vision_model

    try:
        # Call vision model
        prompt = build_ux_review_prompt(context)
        results = call_vision_model(images_b64, prompt=prompt)

        # Update review status
        _ux_review_store[review_id]["status"] = "completed"
        _ux_review_store[review_id]["results"] = results
        _ux_review_store[review_id]["completed_at"] = datetime.now(timezone.utc).isoformat()

        # Append to story's ux_reviews
        review_record = {
            "review_id": review_id,
            "timestamp": _ux_review_store[review_id]["created_at"],
            "image_keys": _ux_review_store[review_id].get("image_keys", []),
            "recommendations": results.get("recommendations", []),
            "overall_score": results.get("overall_score", 0),
            "model_used": "qwen3-vl-plus",
            "status": "completed",
            "results": results,
        }

        # Get current ux_reviews and append
        try:
            current_issue = service.get_issue(story_id)
            current_reviews = current_issue.get("ux_reviews", []) if current_issue else []
            updated_reviews = current_reviews + [review_record]
            service.update_issue(story_id, ux_reviews=updated_reviews)
        except Exception as exc:
            logger.error("Failed to store UX review in story: %s", exc)

    except Exception as exc:
        logger.error("UX review %s failed: %s", review_id, exc, exc_info=True)
        _ux_review_store[review_id]["status"] = "failed"
        _ux_review_store[review_id]["error"] = str(exc)
        _ux_review_store[review_id]["completed_at"] = datetime.now(timezone.utc).isoformat()


@app.post(
    "/api/v1/stories/{story_id}/ux-review",
    response_model=UXReviewResponse,
    status_code=202,
    dependencies=[Depends(auth.require_api_key)],
    tags=["ux-review"],
)
async def create_ux_review(
    story_id: str,
    body: UXReviewRequest,
    background_tasks: BackgroundTasks,
) -> UXReviewResponse:
    """Submit a UX visual review request for a story.

    Accepts image keys, retrieves images from S3, calls DashScope vision model,
    and returns a review_id for polling. Results are stored in story.ux_reviews.

    Rate limited to 10 reviews per hour per story.
    """
    from utils.rate_limiter import check_rate_limit
    from utils.s3_images import get_image_base64, validate_image_format

    # Check story exists
    issue = service.get_issue(story_id)
    if issue is None:
        raise HTTPException(status_code=404, detail=f"story {story_id} not found")

    # Validate image formats
    for key in body.image_keys:
        if not validate_image_format(key):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported image format: {key}",
            )

    # Check rate limit
    if not check_rate_limit(story_id):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded: max 10 reviews per hour per story",
        )

    # Validate images exist in S3 (fail fast before queuing)
    images_b64 = []
    try:
        for key in body.image_keys:
            b64 = get_image_base64(key, settings.s3_bucket)
            images_b64.append(b64)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to fetch images: {exc}") from exc

    # Generate review ID
    review_id = f"uxr-{uuid.uuid4().hex[:12]}"
    created_at = datetime.now(timezone.utc).isoformat()

    # Store initial status
    _ux_review_store[review_id] = {
        "review_id": review_id,
        "story_id": story_id,
        "status": "processing",
        "results": None,
        "error": None,
        "created_at": created_at,
        "completed_at": None,
        "image_keys": body.image_keys,
    }

    # Queue background task
    background_tasks.add_task(
        _process_ux_review,
        review_id,
        story_id,
        images_b64,
        body.context,
    )

    return UXReviewResponse(
        review_id=review_id,
        status="processing",
        message="UX review queued for processing",
    )


@app.get(
    "/api/v1/stories/{story_id}/ux-review/{review_id}",
    response_model=UXReviewStatusResponse,
    dependencies=[Depends(auth.require_api_key)],
    tags=["ux-review"],
)
async def get_ux_review_status(
    story_id: str,
    review_id: str,
) -> UXReviewStatusResponse:
    """Poll for UX review status and results."""
    review = _ux_review_store.get(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail=f"review {review_id} not found")

    if review["story_id"] != story_id:
        raise HTTPException(status_code=404, detail=f"review {review_id} not found")

    return UXReviewStatusResponse(
        review_id=review["review_id"],
        status=review["status"],
        results=review["results"],
        error=review["error"],
        created_at=review["created_at"],
        completed_at=review["completed_at"],
    )
