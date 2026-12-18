"""Request and response models for Athena knowledge articles."""

from typing import Any

from pydantic import BaseModel, Field


class KnowledgeArticle(BaseModel):
    """A knowledge article returned by Athena."""

    id: str
    title: str
    content: str = ""
    tags: list[str] = Field(default_factory=list)
    files: list[dict[str, Any]] = Field(default_factory=list)
    author: str = "unknown"
    created_at: str = ""
    updated_at: str = ""


class KnowledgeListResponse(BaseModel):
    """Validated knowledge articles and their count, with upstream status."""

    articles: list[KnowledgeArticle] = Field(default_factory=list)
    count: int = 0
    degraded: bool = False


class PublishKnowledgeRequest(BaseModel):
    """A knowledge article to publish to Athena."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    content: str = ""
    tags: list[str] = Field(default_factory=list)
    author: str = "hestia"


class PublishKnowledgeResponse(BaseModel):
    """The saved article, if available, and the outcome of publishing."""

    article: KnowledgeArticle | None = None
    published: bool
    degraded: bool = False


KnowledgeArticleRequest = PublishKnowledgeRequest
KnowledgeArticleResponse = KnowledgeArticle
KnowledgeList = KnowledgeListResponse
