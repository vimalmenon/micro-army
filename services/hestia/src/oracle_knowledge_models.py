"""Pydantic models for the Oracle/hub knowledge endpoints.

All fields use snake_case and carry ISO-8601 ``created_at`` / ``updated_at``
timestamp strings so callers can serialize them directly.
"""

from pydantic import BaseModel, Field


class KnowledgeItem(BaseModel):
    """A single published knowledge item."""

    id: str
    title: str
    content: str = ""
    tags: list[str] = []
    author: str = ""
    metadata: dict = {}
    created_at: str = ""
    updated_at: str = ""


class KnowledgeListResponse(BaseModel):
    """List envelope for browsing knowledge items."""

    items: list[KnowledgeItem] = []
    total: int = 0


class KnowledgePublishRequest(BaseModel):
    """Request body for publishing a knowledge item."""

    id: str | None = None
    title: str = Field(..., min_length=1)
    content: str = ""
    tags: list[str] = []
    author: str = ""
    metadata: dict = {}


class KnowledgePublishResponse(BaseModel):
    """Response returned after publishing a knowledge item."""

    id: str
    title: str
    content: str = ""
    tags: list[str] = []
    author: str = ""
    metadata: dict = {}
    created_at: str = ""
    updated_at: str = ""
