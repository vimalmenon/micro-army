"""API schemas for Hestia agent lessons."""

from typing import Literal

from pydantic import BaseModel, Field


class AgentLesson(BaseModel):
    id: str
    agent_id: str
    text: str
    source_outcome_id: str = ""
    evidence: str = ""
    provenance: dict[str, str] = Field(default_factory=dict)
    created_at: str
    hit_count: int = 0
    status: Literal["active", "retired"]
    retired_at: str | None = None


class AgentLessonAddRequest(BaseModel):
    text: str
    source_outcome_id: str | None = None
    evidence: str | None = None
    provenance: dict[str, str] | str | None = None


class AgentLessonListResponse(BaseModel):
    agent_id: str
    items: list[AgentLesson] = Field(default_factory=list)
