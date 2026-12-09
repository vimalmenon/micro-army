from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "argus"


class UploadRequest(BaseModel):
    name: str
    data: str  # base64-encoded image bytes
    key: str | None = None  # optional subfolder


class UploadResponse(BaseModel):
    s3_key: str
    url: str
    uploaded_at: str
