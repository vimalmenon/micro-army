"""Pydantic schemas for the COM-997 grooming pass."""

from pydantic import BaseModel, Field


class GroomingStoryResult(BaseModel):
    identifier: str
    title: str = ""
    previous_state: str
    new_state: str
    decision: str
    reason: str
    small: bool = False
    questions: list[str] = Field(default_factory=list)
    error: str | None = None


class GroomingPassResponse(BaseModel):
    total: int = 0
    flagged: int = 0
    groomed: int = 0
    unchanged: int = 0
    blocked: int = 0
    errors: int = 0
    skipped: int = 0
    results: list[GroomingStoryResult] = Field(default_factory=list)
