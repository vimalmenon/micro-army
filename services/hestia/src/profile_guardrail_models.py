"""API schemas for profile focus-inheritance and skill-scope guardrails."""

from pydantic import BaseModel, Field


class AgentRunAudit(BaseModel):
    id: str = ""
    agent_id: str = ""
    profile: str = ""
    agent_profile: str = ""
    focus: str | None = None
    focus_feature: str | None = None
    focus_source: str = ""
    inheritance_chain: list[str] = Field(default_factory=list)
    skills: list[dict] = Field(default_factory=list)
    skills_by_scope: dict[str, int] = Field(default_factory=dict)
    skill_count: int = 0
    kill_switch: dict = Field(default_factory=dict)
    prompt_snapshot_id: str = ""
    digest_run_id: str = ""
    run_id: str = ""
    recorded_at: str = ""
    mismatch: bool = False
    mismatch_reasons: list[str] = Field(default_factory=list)
    missing_focus: bool = False
    cross_profile_leakage: bool = False
    expected_profile: str = ""
    recorded: bool = True


class AgentRunAuditListResponse(BaseModel):
    items: list[AgentRunAudit] = Field(default_factory=list)


class ProfileFocusStatus(BaseModel):
    profile: str = ""
    label: str = ""
    focus: str | None = None
    focus_feature: str | None = None
    source: str = ""
    missing_focus: bool = False


class ProfileGuardrailAlert(BaseModel):
    kind: str = ""
    severity: str = "warning"
    profile: str = ""
    message: str = ""
    run_ids: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class ProfileGuardrailMetrics(BaseModel):
    runs_per_profile: dict[str, int] = Field(default_factory=dict)
    focus_inheritance_mismatches: int = 0
    mismatches_by_profile: dict[str, int] = Field(default_factory=dict)
    mismatches_by_reason: dict[str, int] = Field(default_factory=dict)
    skills_injected_per_scope: dict[str, int] = Field(default_factory=dict)
    kill_switch: dict = Field(default_factory=dict)


class ProfileGuardrailReport(BaseModel):
    profiles: list[ProfileFocusStatus] = Field(default_factory=list)
    metrics: ProfileGuardrailMetrics = Field(default_factory=ProfileGuardrailMetrics)
    alerts: list[ProfileGuardrailAlert] = Field(default_factory=list)
    recent_runs: list[AgentRunAudit] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checked_at: str = ""
