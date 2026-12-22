"""API schemas for Hestia agent skills, kill switch and prompt snapshots."""

from typing import Literal

from pydantic import BaseModel, Field, SkipValidation

SkillScope = Literal["profile_role", "role", "profile", "shared"]


class AgentSkill(BaseModel):
    id: str
    agent_id: str
    name: str
    content: str
    description: str = ""
    version: int = 1
    status: Literal["active", "retired"] = "active"
    retired_at: str | None = None
    scope: SkillScope = "role"
    scope_id: str = ""
    profile_id: str = ""
    digest: str = ""
    digest_run_id: str = ""
    created_at: str = ""
    updated_at: str = ""
    history: list[dict] = Field(default_factory=list)


class AgentSkillAddRequest(BaseModel):
    name: str
    content: str
    description: str | None = None
    scope: str | None = None
    scope_id: str | None = None
    profile_id: str | None = None
    version: SkipValidation[int] | None = None
    digest_run_id: str | None = None


class AgentSkillListResponse(BaseModel):
    agent_id: str
    items: list[AgentSkill] = Field(default_factory=list)


class SkillKillSwitchRequest(BaseModel):
    scope: str
    scope_id: str | None = None
    agent_id: str | None = None
    profile_id: str | None = None
    disabled: bool = True
    reason: str | None = None


class SkillKillSwitchResponse(BaseModel):
    global_: bool = Field(False, alias="global")
    roles: list[str] = Field(default_factory=list)
    profiles: list[str] = Field(default_factory=list)
    profile_roles: list[str] = Field(default_factory=list)
    scopes: dict[str, bool] = Field(default_factory=dict)
    reason: str = ""
    disabled: bool = False
    updated_at: str = ""

    model_config = {"populate_by_name": True}


class EffectivePromptSnapshot(BaseModel):
    id: str
    agent_id: str
    profile_id: str = ""
    digest_run_id: str = ""
    recorded_at: str = ""
    effective_prompt: str = ""
    prompt_sha256: str = ""
    skills: list[dict] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)
    skill_digests: list[str] = Field(default_factory=list)
    skills_digest: str = ""
    metadata: dict = Field(default_factory=dict)


class EffectivePromptSnapshotListResponse(BaseModel):
    items: list[EffectivePromptSnapshot] = Field(default_factory=list)


class ResolvedSkillsResponse(BaseModel):
    agent_id: str
    profile_id: str = ""
    precedence: list[str] = Field(default_factory=list)
    groups: list[dict] = Field(default_factory=list)
    skills: list[dict] = Field(default_factory=list)
    items: list[dict] = Field(default_factory=list)
    disabled: bool = False
    disabled_by: str | None = None
    digest_run_id: str = ""
    prompt_block: str = ""
    caps: dict = Field(default_factory=dict)
