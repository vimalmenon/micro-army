import hmac

from fastapi import HTTPException, Request

from config import settings

VALID_STATES = {
    "Backlog",
    "Todo",
    "In Progress",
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


def actor(request) -> str:
    return request.headers.get("x-actor", "elara")
