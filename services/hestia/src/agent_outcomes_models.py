"""API schemas for Hestia agent outcomes."""

from typing import Literal

from pydantic import BaseModel, Field


class AgentOutcome(BaseModel):
    id: str
    agent_id: str
    source: str
    signal: Literal["accepted", "rejected", "correct", "incorrect"]
    timestamp: str
    evidence: str = ""


class AgentOutcomeListResponse(BaseModel):
    items: list[AgentOutcome] = Field(default_factory=list)
    total: int = 0
