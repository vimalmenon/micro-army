from pydantic import BaseModel


class UxStoryGeneratorResponse(BaseModel):
    created_identifier: str | None = None
    reason: str | None = None
    suggestion_id: str | None = None
