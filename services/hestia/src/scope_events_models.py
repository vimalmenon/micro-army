"""Pydantic models for scope-change events (COM-822)."""

from pydantic import BaseModel, Field


class ScopeChangeEvent(BaseModel):
    """An emitted scope-change event with downstream propagation results."""

    id: str
    event_type: str = "scope.changed"
    scope_kind: str = "scope"
    profile: str = ""
    from_version: int = 0
    version: int = 0
    action: str = "update"
    actor: str = ""
    reason: str = ""
    changed_fields: list[str] = Field(default_factory=list)
    changed_at: str = ""
    emitted_at: str = ""
    scope: dict = Field(default_factory=dict)
    targets: list[str] = Field(default_factory=list)
    propagation: dict[str, dict] = Field(default_factory=dict)
    persisted: bool = False


class ScopeChangeEventListResponse(BaseModel):
    """Recent scope-change events, newest first."""

    items: list[ScopeChangeEvent] = Field(default_factory=list)
    total: int = 0
