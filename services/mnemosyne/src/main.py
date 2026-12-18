import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import auth
import clio_client
import service
from backup import get_backup_status
from config import settings
from db import get_connection, init_db, table_counts, wal_mode
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from models import (
    BACKLOG_SNAPSHOT_APP,
    BACKLOG_SNAPSHOT_ID,
    ActivityResponse,
    AssigneeUpdateRequest,
    BackupStatus,
    CommentCreateRequest,
    CommentListResponse,
    CommentResponse,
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
    build_backlog_snapshot_item,
)

from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("mnemosyne")
logger = logging.getLogger(__name__)


async def put_item(app: str, id_: str, **fields: Any) -> dict:
    """Upsert a Clio KV item via the existing Clio client."""
    return await clio_client.put_item(app, id_, **fields)


async def persist_backlog_snapshot(
    backlog: list[dict[str, Any]] | dict[str, Any] | None = None,
    *,
    item: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> bool:
    """Write a backlog snapshot to Clio KV and report whether it succeeded."""
    if isinstance(backlog, dict):
        if item is None:
            item = backlog
        backlog = None

    snapshot = (
        item
        if isinstance(item, dict)
        else build_backlog_snapshot_item(backlog, metadata=metadata)
    )
    app = str(snapshot.get("app") or BACKLOG_SNAPSHOT_APP)
    snapshot_id = str(snapshot.get("id") or BACKLOG_SNAPSHOT_ID)
    fields = {key: value for key, value in snapshot.items() if key not in ("app", "id")}
    try:
        await put_item(app, snapshot_id, **fields)
    except Exception as exc:
        logger.error(
            "failed to persist backlog snapshot to Clio KV app=%s id=%s: %s",
            app,
            snapshot_id,
            exc,
        )
        return False

    logger.info(
        "persisted backlog snapshot to Clio KV app=%s id=%s items=%d",
        app,
        snapshot_id,
        len(fields.get("backlog") or []),
    )
    return True


async def refresh_backlog_snapshot(limit: int = 250) -> dict[str, Any]:
    """Compute the backlog snapshot and persist it to Clio KV (fail-soft)."""
    data = service.list_issues(limit=limit)
    backlog = list(data.get("items") or [])
    await persist_backlog_snapshot(backlog)
    return data


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("Starting mnemosyne...")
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


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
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


@app.get(
    "/api/v1/backups/status",
    response_model=BackupStatus,
    dependencies=[Depends(auth.require_api_key)],
)
async def backup_status() -> BackupStatus:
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
        result = service.create_issue(
            body.title,
            body.description,
            body.priority,
            body.parent_id,
            actor=auth.actor(request),
        )
    except ValueError as exc:
        raise _http_error(exc) from exc
    return CreateIssueResponse(**result)


@app.post(
    "/api/v1/issues/import",
    response_model=ImportResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def import_issues(body: ImportRequest) -> ImportResponse:
    try:
        result = service.import_issues([i.model_dump() for i in body.issues])
    except ValueError as exc:
        raise _http_error(exc) from exc
    return ImportResponse(**result)


@app.get(
    "/api/v1/issues",
    response_model=IssueListResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def list_issues(
    state: str | None = None,
    limit: int = Query(default=50, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
) -> IssueListResponse:
    data = service.list_issues(state, limit, offset)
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
async def get_issue(identifier: str) -> IssueResponse:
    issue = service.get_issue(identifier)
    if issue is None:
        raise HTTPException(404, "issue not found")
    return IssueResponse(**issue)


@app.patch(
    "/api/v1/issues/{identifier}",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def update_issue(identifier: str, body: IssueUpdateRequest) -> IssueResponse:
    try:
        service.update_issue(identifier, **body.model_dump())
    except ValueError as exc:
        raise _http_error(exc) from exc

    return IssueResponse(**service.get_issue(identifier))


@app.post(
    "/api/v1/issues/{identifier}/state",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def update_state(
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
async def record_qa_review(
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
async def update_priority(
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
async def delete_issue(identifier: str) -> DeleteIssueResponse:
    return DeleteIssueResponse(**service.delete_issue(identifier))


@app.post(
    "/api/v1/issues/{identifier}/assignee",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def update_assignee(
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
async def list_comments(identifier: str) -> CommentListResponse:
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
async def get_activity(identifier: str) -> ActivityResponse:
    try:
        return ActivityResponse(**service.get_activity(identifier))
    except ValueError as exc:
        raise _http_error(exc) from exc


@app.post(
    "/api/v1/issues/{identifier}/comments",
    response_model=CommentResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def add_comment(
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
async def add_label(
    identifier: str, body: LabelAddRequest, request: Request
) -> IssueResponse:
    try:
        service.add_label(identifier, body.label, auth.actor(request))
    except ValueError as exc:
        raise _http_error(exc) from exc

    return await get_issue(identifier)


@app.delete(
    "/api/v1/issues/{identifier}/labels/{label}",
    response_model=IssueResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def remove_label(identifier: str, label: str, request: Request) -> IssueResponse:
    try:
        service.remove_label(identifier, label, auth.actor(request))
    except ValueError as exc:
        raise _http_error(exc) from exc

    return await get_issue(identifier)


@app.get(
    "/api/v1/users/by-email",
    response_model=UserResponse,
    dependencies=[Depends(auth.require_api_key)],
)
async def find_user_by_email(email: str) -> UserResponse:
    user = service.find_user_by_email(email)
    if user is None:
        raise HTTPException(404, "user not found")
    return UserResponse(**user)
