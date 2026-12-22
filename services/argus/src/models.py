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


class CaptureStatusResponse(BaseModel):
    screenshot_id: str
    capture_status: str | None = None
    capture_error: str | None = None
    capture_job: str | None = None
    scene: str = ""
    website: str = ""
    viewport: str = ""
    scope: str = ""
    url: str | None = None
    source_url: str | None = None


class ScreenshotSuggestion(BaseModel):
    title: str = ""
    description: str = ""
    severity: str = "medium"
    component: str = ""
    standard: str = ""


class ScreenshotSuggestionsResponse(BaseModel):
    screenshot_id: str
    status: str = "none"  # done | failed | pending | none
    suggestions: list[ScreenshotSuggestion] = []
    error: str | None = None
    warnings: list[str] = []
    standards_article: str = "design-standards"
    generated_at: str | None = None
    scene: str = ""
    website: str = ""
    viewport: str = ""
    scope: str = ""
    url: str | None = None
    source_url: str | None = None
    capture_status: str | None = None
    capture_error: str | None = None
    capture_job: str | None = None


class DeleteResponse(BaseModel):
    deleted: bool


class ViewportSpec(BaseModel):
    name: str
    width: int
    height: int


class ViewportMatrixResponse(BaseModel):
    profile: str
    viewports: list[ViewportSpec] = []
    viewport_names: list[str] = []


class MatrixCaptureRequest(BaseModel):
    url: str
    scene: str = ""
    scope: str = ""
    website: str = ""
    screen: str = ""


class MatrixCaptureResponse(BaseModel):
    profile: str
    viewports: list[ViewportSpec] = []
    screen: str = ""
    source_url: str = ""
    items: list[ScreenshotRecord] = []


class ScreenViewportCoverage(BaseModel):
    screen: str
    screen_id: str = ""
    scene: str = ""
    source_url: str | None = None
    viewports: dict[str, bool] = {}
    missing_viewports: list[str] = []
    captures: dict[str, dict] = {}


class ViewportCoverageResponse(BaseModel):
    profile: str
    viewports: list[ViewportSpec] = []
    viewport_names: list[str] = []
    screens: list[ScreenViewportCoverage] = []
    total_screens: int = 0
    total_viewports: int = 0
    total_cells: int = 0
    captured_cells: int = 0
    missing_cells: int = 0
    coverage_pct: float = 0.0
    missing_by_viewport: dict[str, list[str]] = {}
    missing_screens_by_viewport: dict[str, list[str]] = {}
    captured_by_viewport: dict[str, int] = {}
    missing_viewports: list[dict] = []
    complete: bool = False
