from pydantic import BaseModel, Field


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


class IssueCreateRequest(BaseModel):
    title: str
    description: str = ""
    priority: int | None = Field(default=None, ge=0, le=4)
    parent_id: str | None = None


class IssueUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None


class StateUpdateRequest(BaseModel):
    state: str


class PriorityUpdateRequest(BaseModel):
    priority: int = Field(ge=0, le=4)


class AssigneeUpdateRequest(BaseModel):
    email: str


class IssueResponse(BaseModel):
    identifier: str
    title: str
    description: str
    state: str
    priority: int | None
    parent: str | None
    url: str | None
    labels: list[str] = []
    assignee: str | None
    created_at: str | None
    started_at: str | None
    completed_at: str | None


class IssueListResponse(BaseModel):
    items: list[IssueResponse]
    total: int
    next_cursor: str | None = None


class CreateIssueResponse(BaseModel):
    identifier: str
    url: str | None = None


class DeleteIssueResponse(BaseModel):
    identifier: str
    deleted: bool


class UserResponse(BaseModel):
    id: str
    name: str
    email: str
