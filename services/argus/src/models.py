from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "argus"


class UploadRequest(BaseModel):
    name: str | None = None
    data: str | None = None  # base64-encoded image bytes (optional when url given)
    key: str | None = None
    url: str | None = None  # a URL reference (optional when data given)
    scene: str = ""
    website: str = ""  # admin | vimal-menon | complete-automate
    viewport: str = ""
    scope: str = ""
    screenshot_id: str | None = None


class ScreenshotRecord(BaseModel):
    id: str
    name: str
    scene: str
    website: str
    viewport: str = ""
    scope: str = ""
    s3_key: str | None = None
    url: str | None = None
    source_url: str | None = None
    created_at: str
    capture_status: str | None = None
    capture_error: str | None = None
    capture_job: str | None = None


class ScreenshotListResponse(BaseModel):
    items: list[ScreenshotRecord]


class DeleteResponse(BaseModel):
    deleted: bool
