from pydantic import BaseModel, Field
from sophia_models import (
    ScopeChangeDuplicateResolution,
    ScopeChangeDuplicateResolutionRequest,
    ScopeChangeLinkedStory,
    ScopeChangeRequest,
)


class ScopeChangeDuplicateResolutionResponse(BaseModel):
    """Result of dismissing or merging a duplicate flag on a scope change request."""

    request: ScopeChangeRequest
    resolution: ScopeChangeDuplicateResolution
    audit_event_id: str = ""
    candidate_request: ScopeChangeRequest | None = None


class ScopeDecisionRecord(BaseModel):
    id: str = ""
    request_id: str = ""
    reviewer: str = ""
    timestamp: str = ""
    decision: str = ""
    rationale: str = ""
    from_status: str = ""
    to_status: str = ""


class ScopeDecisionListResponse(BaseModel):
    request_id: str = ""
    items: list[ScopeDecisionRecord] = []


class ScopeChangeTransitionRequest(BaseModel):
    to_status: str | None = None
    status: str | None = None
    reviewer: str | None = None
    rationale: str = ""


class ScopeChangeTransitionResponse(BaseModel):
    request: ScopeChangeRequest
    decision: ScopeDecisionRecord | None = None
    applied: bool = True
    error: str | None = None


class ScopeChangeStoryInput(BaseModel):
    title: str = Field(..., min_length=1, pattern=r"\S")
    description: str = ""
    priority: int = Field(3, ge=1, le=4)
    acceptance_criteria: str = ""
    parent: str | None = None


class ScopeChangeStoriesCreateRequest(BaseModel):
    stories: list[ScopeChangeStoryInput] = Field(..., min_length=1)


class ScopeChangeStoryConversionResponse(BaseModel):
    request: ScopeChangeRequest
    created: list[ScopeChangeLinkedStory] = []
