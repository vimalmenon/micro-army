"""API schemas for Hestia agent outcomes."""

from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
)

from shared.qa_evidence import is_http_url

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _validate_link(value: str) -> str:
    if not is_http_url(value):
        raise ValueError("evidence links must be absolute http(s) URLs")
    return value


EvidenceLink = Annotated[str, AfterValidator(_validate_link)]


class AgentOutcome(BaseModel):
    id: NonEmpty
    agent_id: NonEmpty
    source: NonEmpty
    signal: NonEmpty
    story_id: NonEmpty | None = None
    timestamp: str
    evidence: NonEmpty
    evidence_url: EvidenceLink | None = None
    evidence_links: list[EvidenceLink] = Field(default_factory=list)
    details: dict = Field(default_factory=dict)
    profile: str | None = None
    deduplicated: bool = False

    @field_validator("timestamp")
    @classmethod
    def _validate_timestamp(cls, value: str) -> str:
        datetime.fromisoformat(value)
        return value


class AgentOutcomeListResponse(BaseModel):
    items: list[AgentOutcome] = Field(default_factory=list)
