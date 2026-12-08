from pydantic import BaseModel


class HealthResponse(BaseModel):
    service: str = "sophia"
    status: str = "healthy"


class AskRequest(BaseModel):
    question: str


class AskLogsRequest(BaseModel):
    question: str


class Source(BaseModel):
    id: str
    title: str


class AskResponse(BaseModel):
    answer: str
    sources: list[Source]


class BacklogItem(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None
    parent: str | None = None
    url: str | None = None


class BacklogResponse(BaseModel):
    items: list[BacklogItem]


class WikiWriteRequest(BaseModel):
    id: str
    title: str
    content: str
    tags: list[str] = []


class WikiWriteResponse(BaseModel):
    id: str
    title: str
    updated: bool = True


class NextSuggestion(BaseModel):
    identifier: str
    title: str
    priority: int | None = None
    epic: str | None = None


class SuggestNextResponse(BaseModel):
    recommendation: str
    backlog: list[NextSuggestion]


class ImprovementItem(BaseModel):
    title: str
    description: str = ""
    priority: int | None = None


class SuggestImprovementsResponse(BaseModel):
    improvements: list[ImprovementItem]


class DriftResponse(BaseModel):
    findings: str


class CreateStoryRequest(BaseModel):
    title: str
    description: str = ""
    priority: int | None = None
    parent: str | None = None


class CreateStoryResponse(BaseModel):
    identifier: str
    url: str | None = None


class DecisionRequest(BaseModel):
    title: str
    description: str = ""
    priority: int | None = None
    decision: str  # approved | denied | postponed


class DecisionResponse(BaseModel):
    decision: str
    title: str
    identifier: str | None = None


class DigestResponse(BaseModel):
    next: str
    improvements: str
    drift: str
