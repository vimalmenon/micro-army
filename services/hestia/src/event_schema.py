"""POST /api/v1/events body {events: [UserActivityEvent, ...]} -> {accepted, rejected}; Cognito admin-gated (require_admin)."""

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class EventType(str, Enum):
    AUTH_LOGIN = "auth_login"
    AUTH_LOGOUT = "auth_logout"
    PAGE_VIEW = "page_view"
    INTERACTION = "interaction"
    ERROR = "error"
    SESSION_END = "session_end"
    SESSION_CLOSE = "session_close"


class EventUser(BaseModel):
    id: str | None = None
    email: str | None = None
    username: str | None = None


class UserActivityEvent(BaseModel):
    type: EventType
    outcome: str | None = None
    user: EventUser | None = None
    session: str | None = None
    page: str | None = None
    referrer: str | None = None
    element: str | None = None
    message: str | None = None
    stack: str | None = None
    timestamp: datetime | None = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, value):
        if value is None or isinstance(value, datetime):
            return value
        if isinstance(value, str):
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value


class EventIngestRequest(BaseModel):
    events: list[UserActivityEvent] = Field(min_length=1)


class EventIngestResponse(BaseModel):
    accepted: int
    rejected: int = 0
