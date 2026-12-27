import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

_ACCEPTANCE_CRITERIA_RE = re.compile(
    r"^ {0,3}##[ \t]+(?:[0-9]+\.[ \t]+)?acceptance[ \t]+criteria"
    r"(?:[ \t]+#+)?[ \t]*(?:\r?\n|\Z)"
    r"(.*?)(?=^ {0,3}#{1,2}(?:[ \t]|\r?$)|\Z)",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)


def extract_acceptance_criteria(description: object) -> str:
    """Return the markdown acceptance-criteria section body, or an empty string."""
    if not isinstance(description, str):
        return ""
    match = _ACCEPTANCE_CRITERIA_RE.search(description)
    return match.group(1).strip() if match else ""


COMPACT_ISSUE_FIELDS = (
    "identifier",
    "title",
    "state",
    "priority",
    "parent",
    "url",
    "created_at",
    "created_by",
    "started_at",
    "completed_at",
    "grooming_started_at",
    "grooming_completed_at",
    "assignee",
    "qa_verdict",
    "qa_reviewer",
    "qa_reviewed_at",
    "qa_evidence",
    "qa_findings",
    "labels",
    "picked_by_agent",
    "finished_by_agent",
    "picked_at",
    "finished_at",
)


def compact_issue(issue: dict) -> dict:
    return {field: issue[field] for field in COMPACT_ISSUE_FIELDS if field in issue}


class TableCounts(BaseModel):
    issues: int = 0
    comments: int = 0
    history: int = 0
    labels: int = 0


class HealthResponse(BaseModel):
    service: str = "mnemosyne"
    status: str = "ok"
    sqlite_path: str
    wal_mode: str
    counts: TableCounts


class BackupStatus(BaseModel):
    backup_dir: str
    last_backup: str | None = None
    last_backup_age_hours: float | None = None
    stale: bool = True
    max_age_hours: int = 26
    backups_available: int = 0


class IssueCreateRequest(BaseModel):
    title: str
    description: str = ""
    priority: int | None = Field(default=None, ge=0, le=4)
    parent_id: str | None = None
    labels: list[str] = []


class ImportComment(BaseModel):
    author: str | None = None
    body: str = ""
    created_at: str | None = None


class ImportIssue(BaseModel):
    identifier: str
    title: str
    description: str = ""
    state: str = "Backlog"
    priority: int | None = Field(default=None, ge=0, le=4)
    parent_id: str | None = None
    url: str | None = None
    created_at: str | None = None
    created_by: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    grooming_started_at: str | None = None
    grooming_completed_at: str | None = None
    wrapper_id: str | None = None
    linked_at: str | None = None
    updated_at: str | None = None
    assignee: str | None = None
    linear_id: str | None = None
    labels: list[str] = []
    comments: list[ImportComment] = []


class ImportRequest(BaseModel):
    issues: list[ImportIssue]


class ImportResponse(BaseModel):
    imported: int
    updated: int
    total: int


class IssueUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    parent: str | None = None
    priority: int | None = None
    acceptance_criteria: str | None = None
    test_notes: str | None = None
    ux_reviews: list | None = None
    invalidate_qa: bool = False
    qa_specs_revision: str | None = None
    expected_qa_specs_revision: str | None = None


class StateUpdateRequest(BaseModel):
    state: str
    expected_state: str | None = None
    expected_revision: str | None = None


class QAReviewRequest(BaseModel):
    verdict: str
    submission_token: str = Field(min_length=1)
    findings: str = ""
    evidence: list[str] | str | None = None
    reviewer: str | None = None


class QAReviewResponse(BaseModel):
    identifier: str
    state: str
    verdict: str
    findings: str
    evidence: list[str]
    reviewed_at: str
    reviewer: str


class PriorityUpdateRequest(BaseModel):
    priority: int = Field(ge=0, le=4)


class AssigneeUpdateRequest(BaseModel):
    email: str


class CommentCreateRequest(BaseModel):
    body: str
    author: str | None = None


class CommentResponse(BaseModel):
    id: str
    issue_id: str
    author: str | None
    body: str
    created_at: str | None


class CommentListResponse(BaseModel):
    items: list[CommentResponse]
    total: int
    revision: str


class HistoryEntryResponse(BaseModel):
    id: str
    issue_id: str
    field: str
    old_value: str | None
    new_value: str | None
    actor: str | None
    at: str | None


class ActivityResponse(BaseModel):
    state: str
    comments: list[CommentResponse]
    history: list[HistoryEntryResponse]
    revision: str


class LabelAddRequest(BaseModel):
    label: str


class IssueResponse(BaseModel):
    identifier: str
    title: str
    description: str = ""
    state: str
    priority: int | None = None
    parent: str | None = None
    children: list[str] = []
    url: str | None = None
    labels: list[str] = []
    assignee: str | None = None
    created_at: str | None = None
    created_by: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    grooming_started_at: str | None = None
    grooming_completed_at: str | None = None
    wrapper_id: str | None = None
    linked_at: str | None = None
    updated_at: str | None = None
    qa_verdict: str | None = None
    qa_findings: str = ""
    qa_evidence: list[str] = []
    qa_reviewed_at: str | None = None
    qa_reviewer: str | None = None
    qa_submission_token: str | None = None
    qa_specs_revision: str | None = None
    acceptance_criteria: str = ""
    test_notes: str = ""
    ux_reviews: list = []
    picked_at: str | None = None
    finished_at: str | None = None


class IssueListResponse(BaseModel):
    items: list[IssueResponse]
    total: int
    next_cursor: str | None = None


class CreateIssueResponse(BaseModel):
    identifier: str
    url: str | None = None
    created_by: str | None = None


class DeleteIssueResponse(BaseModel):
    identifier: str
    deleted: bool


def find_orphan_stories(
    stories: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return story records whose parent main-story reference is missing/empty.

    Accepts records using either the ``parent`` or ``parent_id`` key and never
    mutates the input list or its records.
    """
    orphans: list[dict[str, Any]] = []
    for story in stories:
        if not isinstance(story, dict) or story.get("main_story"):
            continue
        parent = story.get("parent") if "parent" in story else story.get("parent_id")
        if not str(parent or "").strip():
            orphans.append(story)
    return orphans


def find_main_stories_missing_acceptance_criteria(
    stories: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return main stories whose acceptance_criteria is missing or empty.

    A main story is a story record with no parent (``parent`` or ``parent_id``
    missing/blank). Sub-stories (non-empty parent) are excluded, as are stories
    with populated acceptance criteria (non-blank string or a list/tuple with at
    least one non-blank string). Input records are never mutated; original order
    is preserved.
    """
    candidates: list[dict[str, Any]] = []
    for story in stories:
        if not isinstance(story, dict):
            continue
        parent = story.get("parent") if "parent" in story else story.get("parent_id")
        if str(parent or "").strip():
            continue
        value = story.get("acceptance_criteria")
        if isinstance(value, str):
            has_criteria = bool(value.strip())
        elif isinstance(value, (list, tuple)):
            has_criteria = any(isinstance(item, str) and item.strip() for item in value)
        else:
            has_criteria = False
        if not has_criteria:
            candidates.append(story)
    return candidates


find_stories_missing_acceptance_criteria = find_main_stories_missing_acceptance_criteria


def find_main_story_wrapper(
    items: list[dict[str, Any]], app: str, id: str
) -> dict[str, Any] | None:
    """Return an existing main-story wrapper for the given app+id key, if any.

    A wrapper is a story record keyed by ``app`` and ``id`` whose ``main_story``
    flag is truthy (or unset). Returns None on miss so apply mode can create it.
    """
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("app") or "") != str(app):
            continue
        if str(item.get("id") or "") != str(id):
            continue
        if "main_story" in item and not item.get("main_story"):
            continue
        return item
    return None


def lookup_existing_wrapper(
    items: list[dict[str, Any]], app: str, id: str
) -> dict[str, Any] | None:
    return find_main_story_wrapper(items, app, id)


existing_wrapper_for = find_main_story_wrapper


class UXReviewRequest(BaseModel):
    """Request body for POST /api/v1/stories/{id}/ux-review."""

    image_keys: list[str] = Field(min_length=1, description="S3 keys of images to review")
    review_type: str = Field(default="visual", description="Type of review (visual, accessibility, etc.)")
    context: str = Field(default="", description="Optional context about what's being reviewed")


class UXReviewResponse(BaseModel):
    """Response body for POST /api/v1/stories/{id}/ux-review."""

    review_id: str
    status: str  # 'processing', 'completed', 'failed'
    message: str = ""


class UXReviewStatusResponse(BaseModel):
    """Response body for GET /api/v1/stories/{id}/ux-review/{review_id}."""

    review_id: str
    status: str
    results: dict | None = None
    error: str | None = None
    created_at: str
    completed_at: str | None = None


class ComplianceReport(BaseModel):
    """Story-structure compliance counts."""

    missing_acceptance_criteria: int = 0
    unparented_stories: int = 0


class UserResponse(BaseModel):
    id: str
    name: str
    email: str


class AuditEntryResponse(BaseModel):
    id: str
    story_id: str
    field: str
    old_value: str | None = None
    new_value: str | None = None
    actor: str
    source: str
    created_at: str


class AuditListResponse(BaseModel):
    items: list[AuditEntryResponse]
    total: int


BACKLOG_SNAPSHOT_APP = "po"
BACKLOG_SNAPSHOT_ID = "focus-first-backlog"


def build_backlog_snapshot_item(
    backlog: list[dict[str, Any]] | None = None,
    *,
    app: str = BACKLOG_SNAPSHOT_APP,
    id: str = BACKLOG_SNAPSHOT_ID,
    created_at: str | None = None,
    updated_at: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the Clio KV snapshot item for the focus-first backlog."""
    now = datetime.now(timezone.utc).isoformat()
    updated = updated_at or now
    created = created_at or updated
    extra = {
        key: value
        for key, value in (metadata or {}).items()
        if key not in {"app", "id", "backlog", "created_at", "updated_at"}
    }
    return {
        "app": app,
        "id": id,
        **extra,
        "backlog": list(backlog or []),
        "created_at": created,
        "updated_at": updated,
    }


def build_main_story_wrapper(
    app: str,
    id: str,
    *,
    title: str = "Main story wrapper",
    acceptance_criteria: str = "",
    created_at: str | None = None,
    updated_at: str | None = None,
) -> dict[str, Any]:
    """Build the Clio KV item for the main story wrapper.

    The record is keyed by ``app`` + ``id`` and carries ``main_story`` as
    ``True`` so orphan stories can be linked to it. ``created_at`` and
    ``updated_at`` are ISO 8601 UTC strings (``updated_at`` defaults to
    ``created_at``).
    """
    created = (
        datetime.now(timezone.utc).isoformat() if created_at is None else created_at
    )
    updated = created if updated_at is None else updated_at
    return {
        "app": app,
        "id": id,
        "identifier": id,
        "title": title,
        "main_story": True,
        "acceptance_criteria": acceptance_criteria,
        "created_at": created,
        "updated_at": updated,
    }
