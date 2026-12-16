from pydantic import BaseModel
from sophia_models import ScopeChangeRequest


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
