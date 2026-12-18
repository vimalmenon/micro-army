"""API models for admin user management."""

from datetime import datetime

from pydantic import BaseModel, Field

# ─── Request models ──────────────────────────


class UserCreate(BaseModel):
    """Fields for creating a user."""

    email: str
    name: str
    active: bool = True


class UserUpdate(BaseModel):
    """Fields for partially updating a user."""

    email: str | None = None
    name: str | None = None
    active: bool | None = None


# ─── Response models ─────────────────────────


class User(BaseModel):
    """A user record returned by the admin API."""

    id: str
    email: str
    name: str
    active: bool = True
    created_at: datetime
    updated_at: datetime


class ListResponse(BaseModel):
    """A list of users returned by the admin API."""

    items: list[User] = Field(default_factory=list)


class UserRead(BaseModel):
    """Admin user read payload with ISO 8601 timestamp strings."""

    id: str
    email: str
    name: str
    active: bool = True
    created_at: str
    updated_at: str


class UserListResponse(BaseModel):
    """Admin user list response exposing an items list."""

    items: list[UserRead] = Field(default_factory=list)
