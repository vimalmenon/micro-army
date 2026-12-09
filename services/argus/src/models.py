from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "argus"


class ScreenshotRequest(BaseModel):
    url: str
    full_page: bool = True
    viewport_width: int = 1440
    viewport_height: int = 900


class Suggestion(BaseModel):
    area: str
    severity: str  # high | medium | low
    finding: str
    recommendation: str


class ScreenshotResponse(BaseModel):
    screenshot_key: str
    screenshot_url: str
    suggestions: list[Suggestion]
    captured_at: str
