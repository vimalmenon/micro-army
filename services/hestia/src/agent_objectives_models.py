"""API schemas for Hestia agent objectives."""

from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

ObjectiveSource = Literal["profile_intent", "role_default", "override"]


class AgentObjective(BaseModel):
    text: str
    metric: str | None = None
    source: ObjectiveSource = "role_default"
    responsibility: str | None = None
    profile: str = ""


class AgentObjectiveInput(BaseModel):
    text: str
    metric: str | None = None
    responsibility: str | None = None


class AgentObjectivesResponse(BaseModel):
    agent_id: str
    role_id: str = ""
    agent_name: str = ""
    role: str = ""
    profile: str = ""
    profile_id: str = ""
    source: ObjectiveSource | str = ""
    objectives: list[AgentObjective] = Field(default_factory=list)
    items: list[AgentObjective] = Field(default_factory=list)
    version: int = 1
    created_at: str = ""
    created_by: str = ""
    updated_at: str = ""
    updated_by: str = ""
    history: list[dict] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    intent: dict = Field(default_factory=dict)
    business_intent: dict = Field(default_factory=dict)
    derived: bool = False
    stored: bool = False


class AgentObjectivesSetRequest(BaseModel):
    objectives: list[AgentObjectiveInput | str] | None = None
    text: str | None = None
    metric: str | None = None
    profile: str | None = None
    profile_id: str | None = None
    actor: str | None = None
    reason: str | None = None


class AgentObjectivesRefreshRequest(BaseModel):
    profile: str | None = None
    profile_id: str | None = None
    actor: str | None = None
    reason: str | None = None


class AgentObjectivesInheritanceRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    inherits_objectives: bool = Field(
        validation_alias=AliasChoices("inherits_objectives", "inherit_objectives")
    )
