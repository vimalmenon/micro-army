"""Pydantic models for the improvement tracking system."""

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class Priority(str, Enum):
    """Priority levels for improvements."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Scope(str, Enum):
    """Target scope for improvements."""

    ADMIN = "admin"
    HOME = "home"
    VIMALMENON = "vimalmenon"


class Status(str, Enum):
    """Status of an improvement."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    DELAYED = "delayed"
    CONVERTED = "converted"


class Improvement(BaseModel):
    """An improvement proposed by an agent."""

    id: str = Field(..., description="Unique identifier (UUID)")
    title: str = Field(..., min_length=1, description="Title of the improvement")
    description: str = Field(..., min_length=1, description="Detailed description")
    acceptance_criteria: str = Field(
        ..., min_length=1, description="Acceptance criteria in Given/When/Then format"
    )
    priority: Priority = Field(..., description="Priority level (high/medium/low)")
    category: str = Field(..., min_length=1, description="Category (flexible, can be new)")
    scope: Scope = Field(..., description="Target scope (admin/home/vimalmenon)")
    evidence: str = Field(..., description="Evidence, links, metrics, or rationale")
    proposer: str = Field(..., description="Agent ID who proposed this improvement")
    status: Status = Field(
        default=Status.PROPOSED, description="Current status of the improvement"
    )
    story_id: Optional[str] = Field(
        None, description="Linked story ID after conversion"
    )
    epic_id: Optional[str] = Field(
        None, description="Linked epic ID after conversion"
    )
    created_at: str = Field(..., description="ISO 8601 timestamp of creation")
    updated_at: str = Field(..., description="ISO 8601 timestamp of last update")

    @field_validator("created_at", "updated_at")
    @classmethod
    def validate_timestamp(cls, v: str) -> str:
        """Validate that timestamps are valid ISO 8601 format."""
        try:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"Invalid ISO 8601 timestamp: {v}") from exc
        return v


class ImprovementCreate(BaseModel):
    """Request model for creating a new improvement."""

    title: str = Field(..., min_length=1, description="Title of the improvement")
    description: str = Field(..., min_length=1, description="Detailed description")
    acceptance_criteria: str = Field(
        ..., min_length=1, description="Acceptance criteria in Given/When/Then format"
    )
    priority: Priority = Field(..., description="Priority level (high/medium/low)")
    category: str = Field(..., min_length=1, description="Category (flexible, can be new)")
    scope: Scope = Field(..., description="Target scope (admin/home/vimalmenon)")
    evidence: str = Field(..., description="Evidence, links, metrics, or rationale")
    proposer: str = Field(..., description="Agent ID who proposed this improvement")


class ImprovementUpdate(BaseModel):
    """Request model for updating an improvement."""

    status: Optional[Status] = Field(None, description="New status")
    story_id: Optional[str] = Field(None, description="Linked story ID")
    epic_id: Optional[str] = Field(None, description="Linked epic ID")


class ImprovementListResponse(BaseModel):
    """Response model for listing improvements."""

    items: list[Improvement] = Field(default_factory=list)
    total: int = Field(..., description="Total number of improvements matching filters")
    limit: int = Field(..., description="Page size")
    offset: int = Field(..., description="Pagination offset")


class StoryMapping(BaseModel):
    """Mapping of improvement to story fields during conversion."""

    improvement_id: str = Field(..., description="ID of the improvement")
    title: str = Field(..., min_length=1, description="Story title")
    description: str = Field(..., min_length=1, description="Story description")
    acceptance_criteria: str = Field(
        ..., min_length=1, description="Story acceptance criteria"
    )
    priority: Priority = Field(..., description="Story priority (high/medium/low)")


class EpicInput(BaseModel):
    """Input for epic creation or selection during conversion."""

    id: Optional[str] = Field(None, description="Existing epic ID (if using existing)")
    title: Optional[str] = Field(
        None, min_length=1, description="New epic title (if creating new)"
    )
    description: Optional[str] = Field(
        None, min_length=1, description="New epic description (if creating new)"
    )


class ConversionRequest(BaseModel):
    """Request model for batch converting improvements to epic/stories."""

    improvement_ids: list[str] = Field(
        ..., min_length=1, description="List of improvement IDs to convert"
    )
    epic: EpicInput = Field(..., description="Epic details (new or existing)")
    stories: list[StoryMapping] = Field(
        ..., min_length=1, description="Story mappings for each improvement"
    )


class ConversionResponse(BaseModel):
    """Response model for conversion operation."""

    epic_id: str = Field(..., description="ID of the epic (created or existing)")
    story_ids: list[str] = Field(..., description="IDs of created stories")
    converted_count: int = Field(..., description="Number of improvements converted")
