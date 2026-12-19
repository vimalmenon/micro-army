"""Pydantic schemas for grooming and splitting."""

from typing import Any

from pydantic import BaseModel, Field


class GroomingStoryResult(BaseModel):
    identifier: str
    title: str = ""
    previous_state: str
    new_state: str
    decision: str
    reason: str
    small: bool = False
    questions: list[dict[str, Any] | str] = Field(default_factory=list)
    error: str | None = None
    structure_compliant: bool | None = None
    structure_violations: list[dict] = Field(default_factory=list)


class SplitPassResponse(BaseModel):
    total: int = 0
    split: int = 0
    results: list[dict] = Field(default_factory=list)
    error: str | None = None


class GroomingPassResponse(BaseModel):
    total: int = 0
    flagged: int = 0
    groomed: int = 0
    promoted: int = 0
    unchanged: int = 0
    blocked: int = 0
    errors: int = 0
    skipped: int = 0
    results: list[GroomingStoryResult] = Field(default_factory=list)
    split: SplitPassResponse | None = None


class GroomingStatusResponse(BaseModel):
    promoted: int = 0
    flagged: int = 0
    split: int = 0
    last_grooming_run_at: str | None = None
    last_split_run_at: str | None = None
    last_run_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


GroomingStatus = GroomingStatusResponse
