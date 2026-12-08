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
