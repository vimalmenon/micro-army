"""API schemas for Hestia agent lessons."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SkipValidation

LessonScope = Literal["profile", "role", "shared"]


class AgentLesson(BaseModel):
    id: str
    agent_id: str
    text: str
    source_outcome_id: str = ""
    evidence: str = ""
    provenance: dict[str, str | list[str]] = Field(default_factory=dict)
    created_at: str
    hit_count: int = 0
    status: Literal["active", "retired"]
    retired_at: str | None = None
    scope: LessonScope = "role"
    scope_id: str = ""
    profile_id: str = ""
    evidence_count: int = 1
    version: int = 1
    updated_at: str = ""
    approvals: list[dict] = Field(default_factory=list)
    history: list[dict] = Field(default_factory=list)


class AgentLessonAddRequest(BaseModel):
    text: str
    source_outcome_id: str | None = None
    evidence: str | None = None
    provenance: dict[str, str] | str | None = None
    scope: str | None = None
    scope_id: str | None = None
    profile_id: str | None = None
    # Let the store reject invalid counts without Pydantic coercing bools to ints.
    evidence_count: SkipValidation[int] | None = None


class AgentLessonPromoteRequest(BaseModel):
    scope: str = "shared"
    profile_id: str | None = None
    scope_id: str | None = None
    approval: dict | None = None
    approved_by: str | None = None
    delegated_by: str | None = None
    note: str | None = None


class AgentLessonDemoteRequest(BaseModel):
    scope: str
    profile_id: str | None = None
    scope_id: str | None = None
    reason: str | None = None
    source_profile_id: str | None = None


class AgentLessonListResponse(BaseModel):
    agent_id: str
    items: list[AgentLesson] = Field(default_factory=list)


class AgentLessonScopeGroup(BaseModel):
    scope: LessonScope
    scope_id: str
    rank: int
    items: list[AgentLesson]


class AgentLessonPrecedenceResponse(BaseModel):
    agent_id: str
    profile_id: str | None = None
    precedence: list[str]
    groups: list[AgentLessonScopeGroup]
    items: list[AgentLesson]


class AgentLessonRollbackRequest(BaseModel):
    version: int | None = None
    dry_run: bool = False
    profile_id: str | None = None


class LessonKillSwitchRequest(BaseModel):
    scope: str
    scope_id: str = ""
    disabled: bool = True
    reason: str = ""
    agent_id: str = ""
    profile_id: str = ""


class LessonKillSwitchResponse(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    global_disabled: bool = Field(alias="global")
    roles: list[str]
    profiles: list[str]
    shared: bool
    scopes: dict[str, bool]
    disabled: bool
    reason: str
    updated_at: str


class AgentLessonsDigestRunRequest(BaseModel):
    agents: list[str] | None = None
    max_lessons: int = 3
    dry_run: bool = False


class AgentSelfImprovementDailyRequest(BaseModel):
    agents: list[str] | None = None
    max_lessons: int = 3
    dry_run: bool = False
