import hmac

from config import settings
from fastapi import HTTPException, Request

VALID_STATES = {
    "Backlog",
    "Todo",
    "Pending",
    "In Progress",
    "In Review",
    "Grooming",
    "Ready",
    "Done",
    "Canceled",
    "Archived",
    "Blocked",
    "Duplicate",
}


async def require_api_key(request: Request) -> None:
    key = request.headers.get("x-api-key", "")
    if not settings.api_key or not hmac.compare_digest(
        key.encode(), settings.api_key.encode()
    ):
        raise HTTPException(status_code=401, detail="invalid or missing API key")


async def require_qa_api_key(request: Request) -> None:
    key = request.headers.get("x-qa-api-key", "")
    if (
        not settings.qa_api_key
        or settings.qa_api_key == settings.api_key
        or not hmac.compare_digest(key.encode(), settings.qa_api_key.encode())
    ):
        raise HTTPException(status_code=401, detail="invalid or missing QA API key")


def actor(request) -> str:
    return request.headers.get("x-actor", "elara")
