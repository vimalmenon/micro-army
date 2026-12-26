"""API schemas for Hestia agent performance metrics (COM-44)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RoleMetric(BaseModel):
    key: str
    label: str
    description: str = ""
    unit: str = ""
    value: float | int = 0


class AgentPerformanceMetrics(BaseModel):
    agent_id: str
    profile: str | None = None
    success_rate: float | None = None
    acceptance_rate: float | None = None
    outcome_quality_score: float | None = None
    outcome_quality_score_percent: float | None = None
    outcome_quality: float | None = None
    accepted: int = 0
    rejected: int = 0
    correct: int = 0
    incorrect: int = 0
    feedback_total: int = 0
    success_total: int = 0
    total_outcomes: int = 0
    lessons_applied: int = 0
    lessons_active: int = 0
    lessons_total: int = 0
    objectives_met: int = 0
    objectives_total: int = 0
    role_metric_key: str = ""
    role_metric_label: str = ""
    role_metric_value: float | int = 0
    role_metric_unit: str = ""
    role_metric: RoleMetric | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


class AgentPerformanceListResponse(BaseModel):
    generated_at: str
    profile: str | None = None
    agent_count: int = 0
    total: int = 0
    items: list[AgentPerformanceMetrics] = Field(default_factory=list)


class PerformanceEventRequest(BaseModel):
    metric_key: str | None = None
    value: float | int = 1
    profile: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    timestamp: str | None = None


class PerformanceEventResponse(BaseModel):
    id: str
    agent_id: str
    metric_key: str
    value: float | int
    profile: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    timestamp: str
    created_at: str


class PerformanceEventListResponse(BaseModel):
    items: list[PerformanceEventResponse] = Field(default_factory=list)
    count: int = 0
