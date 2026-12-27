import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from shared.profiles import DEFAULT_STORY_PROFILE, profile_label


class ChatTurn(BaseModel):
    question: str
    answer: str


class AskRequest(BaseModel):
    question: str
    history: list[ChatTurn] = []
    conversation_id: str | None = None


class AskLogsRequest(BaseModel):
    question: str


class Source(BaseModel):
    id: str
    title: str


class Action(BaseModel):
    type: str
    target: str


class ActionRunRequest(BaseModel):
    type: str
    target: str


class AskResponse(BaseModel):
    answer: str
    sources: list[Source]
    actions: list[Action] = []
    conversation_id: str | None = None


class ConversationTurn(BaseModel):
    id: str
    conversation_id: str
    question: str
    answer: str
    sources: list[Source]
    created_at: str


class ConversationSummary(BaseModel):
    conversation_id: str
    title: str
    turn_count: int
    created_at: str
    updated_at: str


class ConversationListResponse(BaseModel):
    conversations: list[ConversationSummary]


class ConversationResponse(BaseModel):
    conversation_id: str
    turns: list[ConversationTurn]


class Thread(BaseModel):
    id: str
    question: str
    answer: str
    sources: list[Source]
    created_at: str


class ThreadListResponse(BaseModel):
    threads: list[Thread]


class ThreadResponse(BaseModel):
    thread: Thread


class BacklogItem(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None
    parent: str | None = None
    deletable: bool = False
    url: str | None = None
    description: str | None = None
    created_at: str | None = None
    created_by: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    grooming_started_at: str | None = None
    grooming_completed_at: str | None = None
    labels: list[str] = []
    sort_order: int | None = None
    picked_by_agent: Literal["homelab", "macbook", "other"] | None = None
    finished_by_agent: Literal["homelab", "macbook", "other"] | None = None
    picked_at: str | None = None
    finished_at: str | None = None
    acceptance_criteria: str = ""


class BacklogEpic(BaseModel):
    identifier: str
    title: str
    stories: list[str] = []


class MainStoryChild(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None
    labels: list[str] = []


class MainStoryGroup(BaseModel):
    identifier: str
    title: str
    children: list[MainStoryChild] = []
    started: bool = False
    total_children: int = 0
    done_children: int = 0


class BacklogResponse(BaseModel):
    items: list[BacklogItem]
    epics: list[BacklogEpic] = []
    orphans: list[str] = []
    main_stories: list[MainStoryGroup] = []


class RoadmapStory(BaseModel):
    identifier: str
    title: str
    priority: int | None = None
    state: str | None = None
    labels: list[str] = []
    description: str | None = None


class RoadmapEpic(BaseModel):
    identifier: str
    title: str
    stories: list[RoadmapStory]


class RoadmapResponse(BaseModel):
    epics: list[RoadmapEpic]
    orphans: list[RoadmapStory] = []


class DependencyLink(BaseModel):
    identifier: str
    title: str | None = None
    cross_epic: bool = False


class TraceabilityStory(BaseModel):
    identifier: str
    title: str
    priority: int | None = None
    state: str | None = None
    labels: list[str] = []
    dependencies: list[DependencyLink] = []


class TraceabilityEpic(BaseModel):
    identifier: str
    title: str
    stories: list[TraceabilityStory]


class DependencyEdge(BaseModel):
    source: str
    target: str
    cross_epic: bool = False


class SharedDependencyConsumer(BaseModel):
    identifier: str
    title: str | None = None


class SharedDependency(BaseModel):
    name: str
    consumers: list[SharedDependencyConsumer] = []
    status: str | None = None


class TraceabilityResponse(BaseModel):
    epics: list[TraceabilityEpic]
    orphans: list[TraceabilityStory] = []
    dependencies: list[DependencyEdge] = []
    shared_dependencies: list[SharedDependency] = []


class FocusRequest(BaseModel):
    focus: str


class FocusResponse(BaseModel):
    focus: str | None = None


class FocusAreaAddRequest(BaseModel):
    name: str
    feature: str | None = None
    profile: str | None = None
    actor: str = "admin"


class FocusAreaActivateRequest(BaseModel):
    name: str
    feature: str | None = None
    profile: str | None = None
    actor: str = "admin"


class FocusAreaDeleteRequest(BaseModel):
    name: str
    profile: str | None = None
    actor: str = "admin"


class FocusAreaClearRequest(BaseModel):
    profile: str | None = None
    actor: str = "admin"


class FocusAreaDeriveRequest(BaseModel):
    profile: str | None = None
    actor: str = "admin"


class FocusAreasFallback(BaseModel):
    focuses: list[str] = []
    active: str | None = None
    features: dict[str, str | None] = {}


class FocusAreasResponse(FocusAreasFallback):
    profile: str = "admin"
    inherited: bool = False
    version: int = 0
    updated_at: str | None = None
    fallback: FocusAreasFallback = Field(default_factory=FocusAreasFallback)


class TelemetryEventRequest(BaseModel):
    event: str
    meta: dict | None = None


class TelemetryRecordResponse(BaseModel):
    recorded: bool


class TelemetryCountsResponse(BaseModel):
    counts: dict[str, int]
    last_event_at: str | None
    total: int


class PushSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscriptionRequest(BaseModel):
    endpoint: str
    keys: PushSubscriptionKeys
    user_agent: str = ""


class PushSubscriptionResponse(BaseModel):
    id: str
    endpoint: str
    created_at: str | None = None
    user_agent: str = ""


class PushSubscriptionListResponse(BaseModel):
    items: list[PushSubscriptionResponse] = []


class VapidPublicKeyResponse(BaseModel):
    public_key: str
    subject: str = ""


class PushDeleteResponse(BaseModel):
    deleted: bool


class PushTestRequest(BaseModel):
    title: str = "Complete Automate — Test notification"
    body: str = "This is a test notification from the admin console. You're all set!"
    url: str | None = None


class PushTestResult(BaseModel):
    endpoint: str
    ok: bool
    error: str = ""


class PushTestResponse(BaseModel):
    sent: int = 0
    failed: int = 0
    results: list[PushTestResult] = []


class CustomNotificationRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    body: str = Field(..., min_length=1, max_length=1000)
    url: str | None = None
    message_id: str | None = None

    @field_validator("title", "body", mode="before")
    @classmethod
    def strip_required_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("must not be empty")
        return value


class NotificationRecord(BaseModel):
    id: str
    title: str = ""
    body: str = ""
    sender: str = ""
    created_at: str | None = None


class NotificationListResponse(BaseModel):
    items: list[NotificationRecord] = []


class CustomNotificationResponse(BaseModel):
    sent: int = 0
    failed: int = 0
    results: list[PushTestResult] = []
    deduped: bool = False
    skipped: bool = False
    notification: NotificationRecord


class StorySpecs(BaseModel):
    identifier: str
    acceptance_criteria: str = ""
    test_notes: str = ""
    copilot_prompt: str = ""
    blocked_by: list[str] = []
    rollback_steps: list[str] = []
    test_evidence: list[str] = []
    failure_handling: str = ""
    blocked_questions: list[dict[str, Any]] = []
    started_at: str | None = None
    completed_at: str | None = None
    picked_by_agent: Literal["homelab", "macbook", "other"] | None = None
    finished_by_agent: Literal["homelab", "macbook", "other"] | None = None
    picked_at: str | None = None
    finished_at: str | None = None
    qa_verdict: str | None = None
    qa_findings: str = ""
    qa_evidence: list[str] = []
    qa_reviewed_at: str | None = None
    qa_reviewer: str | None = None
    submitted_for_review_at: str | None = None
    qa_submission_token: str | None = None
    qa_story_description: str | None = None

    @field_validator(
        "acceptance_criteria",
        "test_notes",
        "copilot_prompt",
        "failure_handling",
        "qa_findings",
        mode="before",
    )
    @classmethod
    def _coerce_str_field(cls, value):
        """Clio may store these as lists; coerce to a newline-joined string."""
        if value is None:
            return ""
        if isinstance(value, list):
            return "\n".join(str(item).strip() for item in value if str(item).strip())
        if isinstance(value, str):
            return value
        return str(value)

    @field_validator("qa_story_description", mode="before")
    @classmethod
    def _coerce_optional_str_field(cls, value):
        if value is None:
            return None
        if isinstance(value, list):
            joined = "\n".join(str(item).strip() for item in value if str(item).strip())
            return joined or None
        if isinstance(value, str):
            return value
        return str(value)

    @field_validator("blocked_by", mode="before")
    @classmethod
    def parse_blocked_by(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("rollback_steps", mode="before")
    @classmethod
    def parse_rollback_steps(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("test_evidence", "qa_evidence", mode="before")
    @classmethod
    def parse_test_evidence(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


class StorySpecsRequest(BaseModel):
    acceptance_criteria: str = ""
    test_notes: str = ""
    copilot_prompt: str = ""
    blocked_by: list[str] = []
    rollback_steps: list[str] = []
    test_evidence: list[str] = []
    failure_handling: str = ""

    @field_validator("rollback_steps", mode="before")
    @classmethod
    def parse_rollback_steps(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("test_evidence", mode="before")
    @classmethod
    def parse_test_evidence(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


class QAReviewRequest(BaseModel):
    verdict: Literal["pass", "fail"]
    findings: str = ""
    evidence: list[str] = []
    agent: str = "quality-analyst"
    submission_token: str | None = None
    # COM-27: Optional gap creation fields
    create_gap: bool = False
    gap_category: str | None = None
    gap_severity: str | None = None

    @field_validator("evidence", mode="before")
    @classmethod
    def parse_evidence(cls, value):
        if isinstance(value, str):
            return [
                item.strip()
                for item in value.replace("\n", ",").split(",")
                if item.strip()
            ]
        return value


class QAReviewResponse(BaseModel):
    identifier: str
    state: str
    verdict: str
    findings: str = ""
    evidence: list[str] = []
    reviewed_at: str
    reviewer: str
    # COM-27: Gap creation result
    gap_created: bool = False
    gap_identifier: str | None = None
    gap_suggestion: str | None = None


class SuggestFocusResponse(BaseModel):
    focus: str
    reasoning: str = ""


class WikiWriteRequest(BaseModel):
    id: str
    title: str
    content: str
    tags: list[str] = []


class WikiWriteResponse(BaseModel):
    id: str
    title: str
    updated: bool = True


class WikiArticleResponse(BaseModel):
    id: str
    title: str = ""
    content: str = ""
    tags: list[str] = []


class WikiArticleSummary(BaseModel):
    id: str
    title: str = ""
    tags: list[str] = []
    author: str = "unknown"
    updated_at: str = ""


class WikiArticleListResponse(BaseModel):
    articles: list[WikiArticleSummary]
    count: int


class WikiArticleUpdateRequest(BaseModel):
    title: str | None = None
    content: str | None = None
    tags: list[str] | None = None


class NextSuggestion(BaseModel):
    identifier: str
    title: str
    priority: int | None = None
    epic: str | None = None
    agent: Literal["homelab", "macbook", "other"] | None = None
    factors: dict | None = None
    analysis_truncated: bool = False


class SuggestNextResponse(BaseModel):
    recommendation: str
    backlog: list[NextSuggestion]
    focus_mapped: bool = True
    computed_at: str | None = None
    stale: bool = False
    backlog_truncated: bool = False
    total_available: int = 0
    pick_reason: str = ""
    allocation_weighted: bool = False
    ready_only: bool = False
    sequencing_conflict: bool = False


class InProgressItem(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None
    parent: str | None = None
    url: str | None = None
    agent: Literal["homelab", "macbook", "other"] | None = None
    started_at: str | None = None
    grooming_started_at: str | None = None
    grooming_completed_at: str | None = None


class InProgressResponse(BaseModel):
    items: list[InProgressItem]
    computed_at: str | None = None
    stale: bool = False


class RecentActivityItem(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None
    picked_at: str | None = None
    finished_at: str | None = None
    picked_by_agent: Literal["homelab", "macbook", "other"] | None = None
    finished_by_agent: Literal["homelab", "macbook", "other"] | None = None
    agent: Literal["homelab", "macbook", "other"] | None = None
    event: str | None = None
    url: str | None = None


class RecentActivityResponse(BaseModel):
    items: list[RecentActivityItem] = []
    computed_at: str | None = None


class StoryAttributionRequest(BaseModel):
    identifier: str
    state: str
    agent: str | None = None
    timestamp: str | None = None


class StoryAttributionResponse(BaseModel):
    identifier: str
    state: str
    fields: dict[str, str] = {}


class ImprovementItem(BaseModel):
    title: str
    description: str = ""
    priority: int | None = None
    planning_benefit: str = ""


class SuggestImprovementsResponse(BaseModel):
    improvements: list[ImprovementItem]


class SuggestStoryRequest(BaseModel):
    profile: str | None = None


class SuggestStoryResponse(BaseModel):
    title: str
    description: str = ""
    profile: str = ""
    profile_choice: dict | None = None
    priority: int | None = None
    template_id: str | None = None
    template_version: int | None = None
    template_version_id: str | None = None


class DriftResponse(BaseModel):
    findings: str


class DuplicateSuggestion(BaseModel):
    identifier: str
    title: str
    state: str = ""
    priority: int | None = None
    url: str | None = None
    score: float
    similarity: float = 0.0
    reason: str = ""


class DuplicateCheckRequest(BaseModel):
    title: str
    description: str = ""


class DuplicateCheckResponse(BaseModel):
    suggestions: list[DuplicateSuggestion]
    duplicates_found: bool = False


class DuplicateStoryInfo(BaseModel):
    identifier: str
    title: str
    state: str = ""
    priority: int | None = None


class DuplicatePair(BaseModel):
    story_a: DuplicateStoryInfo
    story_b: DuplicateStoryInfo
    similarity: float
    shared_tokens: list[str]


class DuplicateCluster(BaseModel):
    stories: list[DuplicateStoryInfo]


class DuplicateScanResponse(BaseModel):
    pairs: list[DuplicatePair]
    clusters: list[list[DuplicateStoryInfo]]
    total_active: int
    total_duplicates: int
    error: str | None = None


class CreateStoryRequest(BaseModel):
    title: str
    description: str = ""
    acceptance_criteria: str = ""
    priority: int | None = None
    parent: str | None = None
    state: str | None = None
    profile: str | None = None
    labels: list[str] = []

    @field_validator("profile")
    @classmethod
    def _profile_on_allowlist(cls, value: str | None) -> str | None:
        if value is not None:
            profile_label(value)  # ProfileLabelError -> 422
        return value


class CreateStoryResponse(BaseModel):
    identifier: str
    url: str | None = None
    profile: str = ""
    profile_choice: dict | None = None


class CreateStoryFromInputRequest(BaseModel):
    input: str
    profile: str | None = None
    template_id: str | None = None

    @field_validator("profile")
    @classmethod
    def _profile_on_allowlist(cls, value: str | None) -> str | None:
        if value is not None:
            profile_label(value)
        return value


class CreateStoryFromInputResponse(BaseModel):
    identifier: str
    url: str | None = None
    title: str
    profile: str = ""
    profile_choice: dict | None = None
    description: str = ""
    priority: int | None = None
    template_id: str | None = None
    template_version: int | None = None
    template_version_id: str | None = None


class DecisionRequest(BaseModel):
    title: str
    description: str = ""
    priority: int | None = None
    decision: str  # approved | denied | postponed


class DecisionResponse(BaseModel):
    decision: str
    title: str
    identifier: str | None = None
    profile: str = ""
    profile_choice: dict | None = None


class NextDecisionRequest(BaseModel):
    identifier: str
    title: str
    decision: str  # pick | later


class DeleteStoryResponse(BaseModel):
    identifier: str
    deleted: bool


class PickStoryResponse(BaseModel):
    identifier: str
    state: str


class PickMainStoryResponse(BaseModel):
    identifier: str
    branch: str
    state: str
    children: list[str] = []


class MainStoryMergeStatusResponse(BaseModel):
    identifier: str
    ready: bool
    total_children: int
    done_children: int
    pending: list[str] = []


class PriorityRequest(BaseModel):
    priority: int


class PriorityResponse(BaseModel):
    identifier: str
    priority: int | None = None


class BulkPriorityRequest(BaseModel):
    identifiers: list[str]
    priority: int


class BulkPriorityStoryResult(BaseModel):
    identifier: str
    priority: int | None = None
    error: str | None = None


class BulkPriorityResponse(BaseModel):
    updated: list[BulkPriorityStoryResult] = Field(default_factory=list)
    failed: list[BulkPriorityStoryResult] = Field(default_factory=list)
    priority: int
    actor: str = ""


class BulkAssignEpicRequest(BaseModel):
    identifiers: list[str]
    epic_identifier: str = Field(..., min_length=1)


class BulkAssignEpicStoryResult(BaseModel):
    identifier: str
    epic_identifier: str = ""
    error: str | None = None


class BulkAssignEpicResponse(BaseModel):
    updated: list[BulkAssignEpicStoryResult] = Field(default_factory=list)
    failed: list[BulkAssignEpicStoryResult] = Field(default_factory=list)
    epic_identifier: str
    actor: str = ""


class ReorderStoryRequest(BaseModel):
    identifier: str
    before_identifier: str | None = None


class ReorderStoryResponse(BaseModel):
    identifier: str
    sort_order: int


class TransitionRequest(BaseModel):
    state: str


class TransitionResponse(BaseModel):
    identifier: str
    state: str


class StatusMigrationReport(BaseModel):
    mapping: dict[str, str]
    migrated: list[dict] = []
    unchanged: int = 0
    unknown: list[dict] = []


class ScreenshotUploadRequest(BaseModel):
    name: str | None = None
    data: str | None = None
    key: str | None = None
    url: str | None = None
    scene: str = ""
    website: str = ""
    viewport: str = ""
    scope: str = ""


class ScreenshotRecord(BaseModel):
    id: str
    name: str
    scene: str
    website: str
    s3_key: str | None = None
    url: str | None = None
    source_url: str | None = None
    viewport: str = ""
    scope: str = ""
    created_at: str
    capture_status: str | None = None
    capture_error: str | None = None
    capture_job: str | None = None


class ScreenshotListResponse(BaseModel):
    items: list[ScreenshotRecord]


class ViewportSpec(BaseModel):
    name: str
    width: int
    height: int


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


class DesignSuggestion(BaseModel):
    title: str
    description: str
    severity: str = "medium"
    component: str = ""
    standard: str = ""


class DesignSuggestResponse(BaseModel):
    screenshot_id: str
    standards_article: str = "design-standards"
    suggestions: list[DesignSuggestion] = []
    warnings: list[str] = []


class CaptureSuggestionsRequest(BaseModel):
    screenshot_id: str


class CaptureSuggestionsResponse(BaseModel):
    screenshot_id: str
    status: str = "done"
    suggestions: list[DesignSuggestion] = []
    error: str | None = None
    warnings: list[str] = []
    standards_article: str = "design-standards"
    persisted: bool = False
    persist_error: str | None = None


class DigestResponse(BaseModel):
    next: str
    improvements: str
    drift: str


class ScriptJobRequest(BaseModel):
    topic: str
    focus_points: list[str] = []
    audience: str = "general"
    length: str = "8-10 minutes"
    tone: str = "professional"


class OutlineSection(BaseModel):
    title: str
    summary: str = ""
    focus_points: list[str] = []
    weight: int = 5


class ScriptSource(BaseModel):
    title: str
    url: str
    content: str = ""


class Chapter(BaseModel):
    time: str
    title: str


class ScriptMetadata(BaseModel):
    title: str = ""
    titles: list[str] = []
    description: str = ""
    tags: list[str] = []
    chapters: list[Chapter] = []


class ScriptJob(BaseModel):
    id: str
    topic: str
    focus_points: list[str] = []
    status: str
    progress: int = 0
    outline: list[OutlineSection] = []
    script: str | None = None
    metadata: ScriptMetadata | None = None
    sources: list[ScriptSource] = []
    error: str | None = None


class ScriptJobListResponse(BaseModel):
    jobs: list[ScriptJob]


class RegenerateRequest(BaseModel):
    focus_points: list[str] = []


class TopicSuggestRequest(BaseModel):
    niche: str = "homelab cloud AI"


class TopicSuggestResponse(BaseModel):
    topics: list[str]


class JobPatchRequest(BaseModel):
    script: str | None = None
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class ReviseRequest(BaseModel):
    scope: str = ""
    focus_points: list[str] = []
    keep_sections: list[str] = []


class EnhanceRequest(BaseModel):
    instruction: str = ""


class BlogJobRequest(BaseModel):
    topic: str
    scope: str = ""
    audience: str = "general"
    length: str = "800-1200 words"
    tone: str = "professional"


class BlogMetadata(BaseModel):
    title: str = ""
    titles: list[str] = []
    description: str = ""
    tags: list[str] = []
    slug: str = ""


class BlogJob(BaseModel):
    id: str
    topic: str
    scope: str = ""
    status: str
    progress: int = 0
    outline: list[OutlineSection] = []
    post: str | None = None
    metadata: BlogMetadata | None = None
    sources: list[ScriptSource] = []
    error: str | None = None


class BlogJobListResponse(BaseModel):
    jobs: list[BlogJob]


class BlogJobPatchRequest(BaseModel):
    post: str | None = None
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class BlogRegenerateRequest(BaseModel):
    scope: str = ""


class ContentItem(BaseModel):
    id: str
    kind: str  # "blog" | "script"
    phase: str
    topic: str
    angle: str = ""
    audience: str = "general"
    tone: str = "professional"
    length: str = ""
    brief: dict | None = None
    outline: list[OutlineSection] = []
    draft: str | None = None
    metadata: dict | None = None
    sources: list[ScriptSource] = []
    error: str | None = None
    created_at: str = ""
    updated_at: str = ""

    @field_validator("outline", "sources", mode="before")
    @classmethod
    def _none_to_empty_list(cls, v):
        # A stale/None list field (e.g. an older stored row) must not 500 the
        # whole list endpoint — coerce None to an empty list.
        return [] if v is None else v


class IdeaRequest(BaseModel):
    topic: str
    angle: str = ""
    audience: str = "general"
    tone: str = "professional"


class ContentItemListResponse(BaseModel):
    items: list[ContentItem]


class BackRequest(BaseModel):
    phase: str


class ContentPatchRequest(BaseModel):
    topic: str | None = None
    angle: str | None = None
    audience: str | None = None
    tone: str | None = None
    length: str | None = None
    brief: dict | None = None
    outline: list[OutlineSection] | None = None
    draft: str | None = None
    metadata: dict | None = None


class Anomaly(BaseModel):
    service: str
    metric: str
    value: str
    baseline: str
    severity: str  # info | warning | critical
    cause: str
    grafana_url: str | None = None
    loki_url: str | None = None
    observed_at: str


class AnomalyFeedResponse(BaseModel):
    anomalies: list[Anomaly]


class LogQueryRequest(BaseModel):
    service: str | None = None
    text: str | None = None
    since_minutes: int = 60
    limit: int = 200


class UnifiedSearchRequest(BaseModel):
    query: str
    limit: int = 20
    since_minutes: int = 60


class ActivityEventUser(BaseModel):
    id: str | None = None
    email: str | None = None
    username: str | None = None


class ActivityEventItem(BaseModel):
    type: str
    outcome: str | None = None
    session: str | None = None
    page: str | None = None
    referrer: str | None = None
    element: str | None = None
    message: str | None = None
    stack: str | None = None
    timestamp: str | None = None
    user: ActivityEventUser | None = None
    ts: int | None = None


class ActivityQueryResponse(BaseModel):
    events: list[ActivityEventItem]
    query: str
    total: int


class AlertActionRequest(BaseModel):
    minutes: int = 60


class AlertRoutingUpdateRequest(BaseModel):
    """Patch one severity tier's alert routing config (all fields optional)."""

    channels: list[str] | None = None
    ack_minutes: int | None = None
    escalate_to: str | None = None
    business_hours_only: bool | None = None
    enabled: bool | None = None


class DigestConfigRequest(BaseModel):
    topics: list[str] = []


class DigestLatestResponse(BaseModel):
    digest: str
    created_at: str | None = None


class Guideline(BaseModel):
    id: str
    title: str
    content: str
    category: str = "general"
    priority: int = 3
    tags: list[str] = []
    created_at: str
    updated_at: str


class GuidelineUpsertRequest(BaseModel):
    id: str | None = None
    title: str
    content: str
    category: str = "general"
    priority: int = 3
    tags: list[str] = []


class GuidelineListResponse(BaseModel):
    items: list[Guideline]


class OracleQueryRequest(BaseModel):
    question: str
    profile: str | None = None


class OracleDecision(BaseModel):
    id: str
    profile: str = ""
    question: str
    decision: str
    rationale: str
    clarifying_question: str = ""
    guidelines_used: list[str] = []
    correct: bool | None = None
    created_at: str


class OracleDecisionResponse(BaseModel):
    decision: OracleDecision


class OracleFocusResponse(BaseModel):
    focus: str
    top_guidelines: list[Guideline] = []
    recent_decisions: list[OracleDecision] = []
    focused: list[str] = []
    defocused: list[str] = []
    active_focus: str | None = None
    active_profile: str = "admin"
    derived_focus_areas: list[str] = []


class ScopeConflict(BaseModel):
    """A single scope-change conflict: a feature whose removal orphans in-flight stories."""

    feature: str
    conflicting_story_ids: list[str] = []
    message: str = ""


class ScopeWarning(BaseModel):
    """A scope-change warning: a removed feature that only has archived stories."""

    feature: str
    archived_story_ids: list[str] = []
    message: str = ""


class ScopeValidationError(BaseModel):
    """Structured 409 payload for a rejected Oracle scope change."""

    conflicts: list[ScopeConflict] = []
    message: str = ""


class OracleScope(BaseModel):
    """Editable, versioned Oracle scope config."""

    scope_text: str
    in_scope: list[str] = []
    out_of_scope: list[str] = []
    version: int = 0
    updated_at: str | None = None
    updated_by: str = "system-default"
    history: list[dict] = []
    warnings: list[ScopeWarning] = []
    archived_story_ids: list[str] = []
    profile: str | None = None

    @model_serializer(mode="wrap")
    def _serialize_scope(self, handler: SerializerFunctionWrapHandler):
        data = handler(self)
        if self.profile is None:
            data.pop("profile", None)
        return data


class OracleScopeUpdateRequest(BaseModel):
    """Update the Oracle scope (scope_text required; lists optional)."""

    scope_text: str = Field(..., min_length=1)
    in_scope: list[str] | None = None
    out_of_scope: list[str] | None = None
    expected_version: int | None = None


class OracleScopePatchRequest(BaseModel):
    """Partially update the Oracle scope (all fields optional; merges over current)."""

    scope_text: str | None = None
    in_scope: list[str] | None = None
    out_of_scope: list[str] | None = None
    expected_version: int | None = None


# ─── Oracle scope versioning & audit (COM-784) ───


class OracleScopeVersion(BaseModel):
    """A single point-in-time snapshot of the Oracle scope."""

    version: int
    scope_text: str
    in_scope: list[str] = []
    out_of_scope: list[str] = []
    updated_by: str = ""
    updated_at: str | None = None
    is_current: bool = False


class OracleScopeVersionListResponse(BaseModel):
    """List of Oracle scope versions (history + current)."""

    items: list[OracleScopeVersion] = []


class OracleParameter(BaseModel):
    """A single named runtime parameter for the Business Oracle."""

    key: str
    label: str = ""
    value: str = ""
    description: str = ""
    kind: str = "tunable"
    read_only: bool = False
    updated_at: str | None = None
    updated_by: str = ""


class OracleParameterListResponse(BaseModel):
    """List of Oracle parameters (scope entries + stored tunables)."""

    items: list[OracleParameter] = []


class OracleParameterUpdate(BaseModel):
    """Payload to update a single Oracle runtime parameter value."""

    value: str


class OracleParameterVersion(BaseModel):
    """A single point-in-time snapshot of a tunable Oracle parameter."""

    version: int
    label: str = ""
    value: str = ""
    description: str = ""
    kind: str = "tunable"
    updated_at: str | None = None
    updated_by: str = ""
    is_current: bool = False


class OracleParameterVersionListResponse(BaseModel):
    """List of Oracle parameter versions (history + current)."""

    items: list[OracleParameterVersion] = []


class OracleScopeDiff(BaseModel):
    """Diff between two Oracle scope versions."""

    from_version: int = Field(..., alias="from")
    to_version: int = Field(..., alias="to")
    scope_text_changed: bool = False
    scope_text_unified: str = ""
    in_scope_added: list[str] = []
    in_scope_removed: list[str] = []
    out_of_scope_added: list[str] = []
    out_of_scope_removed: list[str] = []

    model_config = ConfigDict(populate_by_name=True)


class OracleScopeRollbackRequest(BaseModel):
    """Request to roll the Oracle scope back to a previous version."""

    version: int
    updated_by: str = "admin"
    reason: str = ""


class OracleParameterRollbackRequest(BaseModel):
    """Request to roll an Oracle tunable parameter back to a previous version."""

    version: int
    updated_by: str = "admin"


class ScopeAuditListDiff(BaseModel):
    """Added/removed items in one side of a scope-change audit entry."""

    added: list[str] = []
    removed: list[str] = []


class ScopeAuditEvent(BaseModel):
    """An applied Business Oracle scope change or duplicate flag decision."""

    id: str
    event_type: str = "scope_change"
    action: str = "update"
    actor: str = ""
    reason: str = ""
    from_version: int = 0
    to_version: int = 0
    changed_at: str | None = None
    scope_text_changed: bool = False
    in_scope: ScopeAuditListDiff = ScopeAuditListDiff()
    out_of_scope: ScopeAuditListDiff = ScopeAuditListDiff()
    request_id: str | None = None
    candidate_request_id: str | None = None
    decision: str | None = None
    merged_into: str | None = None
    profile: str | None = None


class ScopeAuditEventListResponse(BaseModel):
    """List of recent scope-change audit events, newest first."""

    items: list[ScopeAuditEvent] = []


# ─── Oracle scope profiles (COM-819) ───


class ScopeProfileBusinessIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    what: str = ""
    audience: str = ""
    goals: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_aliases(cls, value):
        if isinstance(value, dict):
            data = dict(value)
            if "what" not in data and "product" in data:
                data["what"] = data["product"]
            data.pop("product", None)
            if "metrics" not in data and "outcomes" in data:
                data["metrics"] = data["outcomes"]
            data.pop("outcomes", None)
            return data
        return value

    @field_validator("what", "audience", "goals", "metrics", mode="before")
    @classmethod
    def default_null_field(cls, value, info: ValidationInfo):
        if value is not None:
            return value
        return [] if info.field_name in ("goals", "metrics") else ""


class ScopeProfile(BaseModel):
    """A named snapshot of the Oracle scope."""

    name: str
    label: str = ""
    scope_text: str = ""
    in_scope: list[str] = []
    out_of_scope: list[str] = []
    business_intent: ScopeProfileBusinessIntent = Field(
        default_factory=ScopeProfileBusinessIntent
    )
    created_at: str | None = None
    updated_at: str | None = None
    source_profile_id: str | None = None
    last_applied_at: str | None = None
    last_applied_by: str | None = None
    oracle_query_count: int = 0
    po_pick_count: int = 0


class ScopeProfileTimelineEvent(BaseModel):
    id: str
    profile: str
    action: str
    kind: str = "edit"
    actor: str = ""
    timestamp: str | None = None
    summary: str = ""
    reason: str = ""
    from_version: int = 0
    to_version: int = 0
    scope_text_changed: bool = False
    audit_ref: str | None = None


class ScopeProfileTimelineResponse(BaseModel):
    profile: str
    items: list[ScopeProfileTimelineEvent] = []
    audit_url: str = "/api/v1/oracle/scope/audit"


class ProfileProgressQuestion(BaseModel):
    question: str = Field(..., min_length=1)


class ProfileProgressStory(BaseModel):
    identifier: str = ""
    title: str = ""
    state: str = ""
    priority: int | None = None
    url: str | None = None
    parent: str | None = None
    feature: str = "unclassified"
    blocked_by: list[str] = Field(default_factory=list)
    blocker_states: dict[str, str] = Field(default_factory=dict)


class ProfileProgressSummary(BaseModel):
    total: int = 0
    shipped: int = 0
    in_flight: int = 0
    blocked: int = 0
    coverage_pct: float = 0.0


class ProfileProgressEpic(BaseModel):
    identifier: str = ""
    title: str = ""
    state: str = ""
    priority: int | None = None
    url: str | None = None
    total_stories: int = 0
    shipped: int = 0
    in_flight: int = 0
    blocked: int = 0
    states: dict[str, int] = Field(default_factory=dict)
    coverage_pct: float = 0.0
    story_ids: list[str] = Field(default_factory=list)


class ProfileProgressFeature(ProfileProgressSummary):
    feature: str = "unclassified"
    states: dict[str, int] = Field(default_factory=dict)
    stories: list[ProfileProgressStory] = Field(default_factory=list)


class ProfileProgressScopeChange(ScopeProfileTimelineEvent):
    id: str = ""
    profile: str = ""
    action: str = ""


class ProfileProgressResponse(BaseModel):
    profile: str = ""
    feature: str | None = None
    total_stories: int = 0
    shipped_count: int = 0
    in_flight_count: int = 0
    blocked_count: int = 0
    summary: ProfileProgressSummary = Field(default_factory=ProfileProgressSummary)
    states: dict[str, int] = Field(default_factory=dict)
    shipped: list[ProfileProgressStory] = Field(default_factory=list)
    in_flight: list[ProfileProgressStory] = Field(default_factory=list)
    blocked: list[ProfileProgressStory] = Field(default_factory=list)
    epics: list[ProfileProgressEpic] = Field(default_factory=list)
    features: list[ProfileProgressFeature] = Field(default_factory=list)
    scope_changes: list[ProfileProgressScopeChange] = Field(default_factory=list)
    sections: dict[str, bool] = Field(default_factory=dict)
    partial: bool = False
    warnings: list[str] = Field(default_factory=list)
    computed_at: str | None = None
    cache_ttl_seconds: int = 60
    fingerprint: str = ""


class ScopeAllocations(BaseModel):
    """Per-profile work-allocation percentages (sum must be 100)."""

    admin: int = 20
    vimalmenon: int = 30
    completeautomate: int = 50


class ScopeQuotaProfile(BaseModel):
    name: str
    target_pct: int
    actual_pct: float
    actual_count: int
    delta_pct: float
    on_target: bool
    within_tolerance: bool


class ScopeQuotaResponse(BaseModel):
    window_days: int = 30
    tolerance_pct: int = 10
    total_stories: int = 0
    profile_total: int = 0
    profiles: list[ScopeQuotaProfile] = []
    neutral_count: int = 0
    neutral_pct: float = 0.0
    untagged_count: int = 0
    untagged_pct: float = 0.0


class AllocationProposal(BaseModel):
    """A pending per-profile allocation proposal from the rebalance job."""

    id: str
    status: str = "pending"
    proposed: dict[str, int]
    current: dict[str, int]
    rationale: str = ""
    signal_snapshot: dict = {}
    actor: str = "allocation-job"
    created_at: str = ""
    updated_at: str | None = None


class AllocationProposalListResponse(BaseModel):
    items: list[AllocationProposal]


class ScopeProfileCreate(BaseModel):
    """Create a named scope profile (scope fields optional; snapshots current scope)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    label: str = ""
    scope_text: str | None = None
    in_scope: list[str] | None = None
    out_of_scope: list[str] | None = None
    business_intent: ScopeProfileBusinessIntent | None = None


class ScopeProfileUpdate(BaseModel):
    """Partially update a named scope profile."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = None
    scope_text: str | None = None
    in_scope: list[str] | None = None
    out_of_scope: list[str] | None = None
    expected_version: int | None = None
    business_intent: ScopeProfileBusinessIntent | None = None


class ScopeProfileCloneRequest(BaseModel):
    """Clone a scope profile under a new unique name."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    label: str = ""


class ScopeProfileFieldError(BaseModel):
    """One field-level schema violation for a scope profile payload (COM-949)."""

    field: str
    code: str
    message: str


class ScopeProfileValidationDetail(BaseModel):
    """Structured 422 detail returned for scope profile schema failures."""

    message: str
    field: str | None = None
    schema_version: int = 1
    errors: list[ScopeProfileFieldError] = []


class ScopeProfileSchemaResponse(BaseModel):
    """Versioned scope profile schema metadata for the admin UI (COM-949)."""

    version: int
    fields: dict[str, dict] = {}
    cross_field: list[str] = []


class ScopeProfileListResponse(BaseModel):
    """List of named scope profiles + the active profile pointer."""

    items: list[ScopeProfile] = []
    active_profile: str = "default"
    allocations: ScopeAllocations = Field(default_factory=ScopeAllocations)


class ScopeProfileActivateResponse(BaseModel):
    """Result of activating a named scope profile."""

    active_profile: str
    scope_version: int = 0
    profile: ScopeProfile


class ScopeActivationSnapshot(BaseModel):
    scope_text: str = ""
    in_scope: list[str] = []
    out_of_scope: list[str] = []


class ScopeActivationDiff(BaseModel):
    changed: bool = False
    scope_text_changed: bool = False
    scope_text_unified: str = ""
    in_scope_added: list[str] = []
    in_scope_removed: list[str] = []
    out_of_scope_added: list[str] = []
    out_of_scope_removed: list[str] = []


class ScopeProfileActivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False
    diff_hash: str | None = None


class ScopeProfileActivationPreview(BaseModel):
    profile: str
    label: str = ""
    requires_confirmation: bool = True
    already_active: bool = False
    current_version: int = 0
    current_scope: ScopeActivationSnapshot = Field(
        default_factory=ScopeActivationSnapshot
    )
    proposed_scope: ScopeActivationSnapshot = Field(
        default_factory=ScopeActivationSnapshot
    )
    diff: ScopeActivationDiff = Field(default_factory=ScopeActivationDiff)
    diff_hash: str = ""


class ScopeProfileActivationConfirmation(BaseModel):
    confirmation_required: bool = True
    stale: bool = False
    message: str
    preview: ScopeProfileActivationPreview


class ScopeDriftDormantFeature(BaseModel):
    feature: str


class ScopeDriftStory(BaseModel):
    identifier: str
    feature: str


class ScopeDriftResponse(BaseModel):
    scope_version: int | None = None
    total_classified_stories: int = 0
    dormant_features: list[ScopeDriftDormantFeature] = []
    out_of_scope_stories: list[ScopeDriftStory] = []
    error: str | None = None


class ScopeProfileHealthWarning(BaseModel):
    """A catalog reference in a scope profile that is no longer valid."""

    kind: str
    reference: str
    field: str = ""
    message: str = ""


class ScopeProfileHealthProfile(BaseModel):
    """Health findings for one scope profile."""

    name: str
    label: str = ""
    healthy: bool = True
    warnings: list[ScopeProfileHealthWarning] = []


class ScopeProfileHealthResponse(BaseModel):
    """Scope profile health check result."""

    profiles: list[ScopeProfileHealthProfile] = []
    total_warnings: int = 0
    checked_at: str | None = None
    error: str | None = None


class ScopeProfileDrift(BaseModel):
    name: str
    label: str = ""
    drifted: bool = False
    dormant_features: list[ScopeDriftDormantFeature] = []
    out_of_scope_stories: list[ScopeDriftStory] = []


class ScopeProfileDriftResponse(BaseModel):
    profiles: list[ScopeProfileDrift] = []
    total_classified_stories: int = 0
    error: str | None = None


# ─── Oracle scope change requests (COM-779) ───


class ScopeChangeDiffPart(BaseModel):
    """Part of a scope change diff preview."""

    changed: bool = False
    unified: str = ""
    added: list[str] = []
    removed: list[str] = []


class ScopeChangeLinkedStory(BaseModel):
    """A backlog story created from an approved scope change request."""

    identifier: str
    title: str = ""
    url: str | None = None
    priority: int = 3
    created_at: str = ""


class ScopeChangeDuplicateCandidate(BaseModel):
    """An open scope change request likely duplicating a new request."""

    request_id: str = ""
    status: str = ""
    similarity: float = 0.0
    reasons: list[str] = []
    shared_in_scope: list[str] = []
    shared_out_of_scope: list[str] = []


class ScopeChangeIntakeConflict(BaseModel):
    """A scope conflict detected against open requests or active stories."""

    kind: str = ""
    message: str = ""
    request_id: str | None = None
    entry: str | None = None
    field: str | None = None
    other_field: str | None = None
    feature: str | None = None
    story_ids: list[str] = []


class ScopeChangeDuplicateResolution(BaseModel):
    """A recorded resolution for a flagged duplicate pair on a scope change request."""

    candidate_request_id: str
    decision: str
    actor: str = "admin"
    reason: str = ""
    decided_at: str = ""
    merged_into: str | None = None
    audit_event_id: str = ""


class ScopeChangeMergedRequest(BaseModel):
    """A duplicate scope change request merged into this canonical request."""

    request_id: str
    requested_by: str = ""
    note: str = ""
    merged_at: str = ""
    merged_by: str = ""


class ScopeChangeRequest(BaseModel):
    """A governed Oracle scope change request."""

    id: str
    status: str
    requested_by: str = ""
    requested_at: str | None = None
    created_at: str = ""
    updated_at: str = ""
    note: str = ""
    base_version: int = 0
    proposed_scope_text: str = ""
    proposed_in_scope: list[str] = []
    proposed_out_of_scope: list[str] = []
    diff: dict = {}
    reviewer: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None
    applied_version: int | None = None
    linked_stories: list[ScopeChangeLinkedStory] = []
    submitted_at: str | None = None
    review_started_at: str | None = None
    status_changed_at: str | None = None
    status_age_seconds: int = 0
    status_age_hours: float = 0.0
    time_in_state_seconds: int = 0
    time_in_state_hours: float = 0.0
    state_durations_seconds: dict[str, int] = Field(default_factory=dict)
    total_cycle_seconds: int = 0
    sla_hours: float | None = None
    sla_due_at: str | None = None
    sla_status: str = "not_applicable"
    seconds_overdue: int = 0
    overdue: bool = False
    escalation_flag: bool = False
    escalated: bool = False
    duplicate_candidates: list[ScopeChangeDuplicateCandidate] = []
    conflicts: list[ScopeChangeIntakeConflict] = []
    duplicate_resolutions: list[ScopeChangeDuplicateResolution] = []
    merged_into: str | None = None
    merged_at: str | None = None
    resolution: str | None = None
    merged_requests: list[ScopeChangeMergedRequest] = []


class ScopeChangeRequestListResponse(BaseModel):
    """List of Oracle scope change requests."""

    items: list[ScopeChangeRequest] = []


class ScopeChangeRequestCreate(BaseModel):
    """Payload to create a scope change request."""

    proposed_scope_text: str = Field(..., min_length=1)
    in_scope: list[str] | None = None
    out_of_scope: list[str] | None = None
    requested_by: str = "admin"
    note: str = ""
    reviewer: str | None = None


class ScopeChangeRequestReview(BaseModel):
    """Payload to approve or reject a scope change request."""

    reviewer: str = "admin"
    note: str | None = None


class ScopeChangeDuplicateResolutionRequest(BaseModel):
    """Payload to dismiss or merge a flagged duplicate pair."""

    actor: str = "admin"
    reason: str = ""


# ─── Oracle scope-change impact preview (COM-853) ───


class ScopeImpactRollup(BaseModel):
    """A feature-progress rollup bucket affected by a proposed scope change."""

    feature: str = ""
    done: int = 0
    total: int = 0
    affected_story_ids: list[str] = []
    effect: str = ""


class ScopeImpactRoute(BaseModel):
    """A Sophia intent route affected by a proposed scope change."""

    key: str = ""
    label: str = ""
    affected: bool = False
    reason: str = ""


class ScopeImpactConsumer(BaseModel):
    """A downstream consumer of the Oracle scope flagged by a proposed change."""

    name: str = ""
    affected: bool = False
    reason: str = ""


class ScopeImpactAllocationProfile(BaseModel):
    """Simulated PO allocation share for one profile."""

    name: str = ""
    target_pct: int = 0
    current_count: int = 0
    current_pct: float = 0.0
    affected_count: int = 0
    projected_count: int = 0
    projected_pct: float = 0.0
    delta_pct: float = 0.0
    over_allocated: bool = False


class ScopeImpactAllocation(BaseModel):
    """Simulated effect of a scope change on PO allocation percentages."""

    total_active_stories: int = 0
    untagged_active_count: int = 0
    projected_active_stories: int = 0
    untagged_projected_count: int = 0
    profiles: list[ScopeImpactAllocationProfile] = []


class ScopeImpactActiveSprint(BaseModel):
    """Simulated effect of a scope change on active sprint capacity."""

    total_stories: int = 0
    affected_count: int = 0
    affected_story_ids: list[str] = []
    remaining_capacity: int = 0
    capacity_after_pct: float = 0.0
    states: dict[str, int] = {}


class ScopeImpactWarning(BaseModel):
    """A conflict or over-allocation warning surfaced by a scope change."""

    kind: str = ""
    message: str = ""
    feature: str | None = None
    profile: str | None = None
    story_ids: list[str] = []
    target_pct: int | None = None
    projected_pct: float | None = None


class ScopeImpactPreview(BaseModel):
    """Read-only blast-radius preview for a proposed scope change."""

    request_id: str = ""
    base_version: int = 0
    rollups: list[ScopeImpactRollup] = []
    intent_routes: list[ScopeImpactRoute] = []
    downstream_consumers: list[ScopeImpactConsumer] = []
    allocation_impact: ScopeImpactAllocation | None = None
    active_sprint: ScopeImpactActiveSprint | None = None
    warnings: list[ScopeImpactWarning] = []
    computed_at: str = ""


# ─── Oracle scope-change simulation sandbox (COM-872) ───


class SimulationRequest(BaseModel):
    """Payload to stage a read-only Oracle scope-change simulation."""

    scope_text: str = Field(..., min_length=1)
    in_scope: list[str] | None = None
    out_of_scope: list[str] | None = None
    requested_by: str = "admin"


class SimulationFeatureDiff(BaseModel):
    """Added/removed features in a simulated scope change."""

    added: list[str] = []
    removed: list[str] = []


class SimulationStoryEffect(BaseModel):
    """A story reclassified or orphaned by a simulated scope change."""

    identifier: str = ""
    title: str = ""
    state: str = ""
    feature: str = ""
    effect: str = ""


class SimulationFocusEffect(BaseModel):
    """A focus area defocused by a simulated scope change."""

    name: str = ""
    feature: str | None = None
    effect: str = ""


class SimulationDiff(BaseModel):
    """Before/after diff of a simulated scope change (no live mutation)."""

    scope_text_changed: bool = False
    scope_text_unified: str = ""
    features: SimulationFeatureDiff = SimulationFeatureDiff()
    stories: list[SimulationStoryEffect] = []
    orphaned_count: int = 0
    reclassified_count: int = 0
    re_routed_count: int = 0
    focus_areas: list[SimulationFocusEffect] = []


class SimulationError(BaseModel):
    """A structured validation error surfaced by a failed simulation."""

    feature: str = ""
    conflicting_story_ids: list[str] = []
    message: str = ""


class SimulationResult(BaseModel):
    """A staged, invalid, or applied scope-change simulation."""

    id: str
    status: str
    requested_by: str = ""
    requested_at: str | None = None
    base_version: int = 0
    proposed_scope_text: str = ""
    proposed_in_scope: list[str] = []
    proposed_out_of_scope: list[str] = []
    diff: SimulationDiff | None = None
    errors: list[SimulationError] = []
    applied_version: int | None = None
    applied_at: str | None = None
    audit_ref: str | None = None
    diff_hash: str | None = None
    approver: str | None = None
    approved_at: str | None = None
    rejected_by: str | None = None
    rejected_at: str | None = None
    rejection_reason: str | None = None
    audit: dict = {}


class SimulationApplyRequest(BaseModel):
    """Payload to apply a staged scope-change simulation."""

    updated_by: str = "admin"


class ScopeApprovalRequest(BaseModel):
    """Payload to approve a staged simulation."""

    approver: str = "admin"


class ScopeRejectRequest(BaseModel):
    """Payload to reject a staged simulation with a reason."""

    approver: str = "admin"
    reason: str = ""


class OracleFocusChatRequest(BaseModel):
    message: str


class OracleFocusChatResponse(BaseModel):
    action: str
    target: str = ""
    clarifying_question: str = ""
    focused: list[str] = []
    defocused: list[str] = []


class Proposal(BaseModel):
    id: str
    type: str = "new_guideline"
    title: str = ""
    content: str = ""
    category: str = "general"
    priority: int = 3
    status: str = "pending"
    created_at: str
    key: str = ""
    label: str = ""
    value: str = ""
    description: str = ""
    kind: str = "tunable"
    check: str = ""
    payoff: str = ""
    reason: str = ""
    rejection_reason: str = ""


class ProposalListResponse(BaseModel):
    items: list[Proposal]


class OracleParameterReviewResponse(BaseModel):
    proposals_emitted: int = 0
    no_op: bool = False
    skipped_reasons: list[str] = []


class GapItem(BaseModel):
    title: str
    description: str = ""
    severity: str = "medium"
    priority: int = 3


class GapReportResponse(BaseModel):
    gaps: list[GapItem] = []
    baseline: list[Guideline] = []


class OracleQuestion(BaseModel):
    id: str
    question: str
    answer: str = ""
    status: str = "pending"
    created_at: str
    answered_at: str | None = None


class OracleQuestionListResponse(BaseModel):
    items: list[OracleQuestion]


class OracleQuestionRequest(BaseModel):
    question: str


class OracleAnswerRequest(BaseModel):
    answer: str


class OracleDigestResponse(BaseModel):
    updated: bool
    summary: str = ""
    last_digest_at: str | None = None


class SyncResultResponse(BaseModel):
    """Result of one Oracle<->PO sync cycle (COM-825)."""

    synced_at: str = ""
    scope_text: str = ""
    focus: str = ""
    digest_updated: bool = False
    digest_summary: str = ""


class OracleKnowledgeResponse(BaseModel):
    content: str = ""
    updated_at: str | None = None


class OracleKnowledgeItem(BaseModel):
    """A single Oracle knowledge item."""

    id: str
    title: str
    content: str = ""
    tags: list[str] = []
    author: str = ""
    metadata: dict = {}
    created_at: str = ""
    updated_at: str = ""


class OracleKnowledgeListResponse(BaseModel):
    """The response for browsing Oracle knowledge items."""

    items: list[OracleKnowledgeItem] = []
    total: int = 0


class OracleKnowledgePublishRequest(BaseModel):
    """A request to publish an Oracle knowledge item."""

    id: str | None = None
    title: str = Field(..., min_length=1)
    content: str = ""
    tags: list[str] = []
    metadata: dict = {}


class CompleteStoryResponse(BaseModel):
    identifier: str
    state: str


class ReadinessChecklistItem(BaseModel):
    key: str
    label: str
    passed: bool = False
    reason: str = ""
    blocking: bool = True


class ReadinessStory(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None
    missing_sections: list[str] = []
    parent: str | None = None
    epic_linked: bool = False
    ready: bool = False
    url: str | None = None
    checklist: list[ReadinessChecklistItem] = []


class ReadinessSummary(BaseModel):
    total: int = 0
    ready: int = 0
    needs_work: int = 0


class ReadinessResponse(BaseModel):
    stories: list[ReadinessStory] = []
    summary: ReadinessSummary


class StoryStructureComplianceResponse(BaseModel):
    total: int = 0
    missing_acceptance_criteria: int = 0
    placeholder_acceptance_criteria: int = 0
    blocked_placeholder_acceptance_criteria: int = 0
    unparented: int = 0


class CoverageGapItem(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None
    url: str | None = None
    detail: str | None = None


class CoverageEpicOption(BaseModel):
    identifier: str
    title: str
    state: str | None = None
    priority: int | None = None


class CoverageGapsSummary(BaseModel):
    orphans: int = 0
    empty_epics: int = 0
    stale_epics: int = 0
    epics_missing_ac: int = 0
    total: int = 0


class CoverageGapsResponse(BaseModel):
    orphans: list[CoverageGapItem] = []
    empty_epics: list[CoverageGapItem] = []
    stale_epics: list[CoverageGapItem] = []
    epics_missing_ac: list[CoverageGapItem] = []
    epics: list[CoverageEpicOption] = []
    summary: CoverageGapsSummary


class AssignStoryToEpicRequest(BaseModel):
    epic_identifier: str = Field(..., min_length=1)


class AssignStoryToEpicResponse(BaseModel):
    identifier: str
    epic_identifier: str


class BurndownPoint(BaseModel):
    date: str
    remaining: int
    ideal: float
    created: int = 0
    finished: int = 0


class BurndownResponse(BaseModel):
    start: str | None = None
    end: str | None = None
    total: int = 0
    remaining: int = 0
    completed: int = 0
    points: list[BurndownPoint] = []
    empty: bool = False
    projected_days_to_finish: int | None = None
    projected_finish_date: str | None = None
    rate_basis: str | None = None


class WipAgingItem(BaseModel):
    identifier: str
    title: str
    state: str
    priority: int | None = None
    url: str | None = None
    agent: str | None = None
    state_since: str | None = None
    state_since_source: str | None = None
    age_hours: float | None = None
    age_days: float | None = None
    threshold_hours: float
    needs_attention: bool


class WipAgingSummary(BaseModel):
    total: int
    in_progress: int
    blocked: int
    needs_attention: int
    oldest_age_hours: float | None = None


class WipAgingResponse(BaseModel):
    generated_at: str
    thresholds: dict[str, float]
    sort: str
    items: list[WipAgingItem]
    summary: WipAgingSummary


class QAQuestion(BaseModel):
    id: str
    role: str
    question: str
    answer: str = ""
    status: str = "open"
    author: str = ""
    created_at: str = ""
    answered_at: str | None = None


class QAListResponse(BaseModel):
    items: list[QAQuestion] = []


class QACreateRequest(BaseModel):
    role: str
    question: str


class QAAnswerRequest(BaseModel):
    answer: str


class CodeAnalyzeRequest(BaseModel):
    identifier: str
    repo_context: str | None = None


class CodeAnalysis(BaseModel):
    identifier: str
    title: str = ""
    affected_files: list[str] = []
    risk: str = "medium"
    effort: str = "M"
    notes: str = ""
    code_inspected: bool = False
    standards: list[str] = []


class CodeAnalysisResponse(CodeAnalysis):
    pass


class CodeAnalysisListResponse(BaseModel):
    items: list[CodeAnalysis] = []


class CodeSuggestRequest(BaseModel):
    areas: list[str] = []
    limit: int = 5


class ServiceProposalRequest(BaseModel):
    service: str
    focus: str = ""


class ServiceProposal(BaseModel):
    id: str
    title: str = ""
    target_service: str = ""
    kind: str = "k8s"
    files: list[str] = []
    change_summary: str = ""
    diff_sketch: str = ""
    rationale: str = ""
    risk: str = "medium"
    effort: str = "M"
    test_plan: str = ""
    status: str = "pending"
    created_at: str = ""
    created_identifier: str | None = None


class ServiceProposalListResponse(BaseModel):
    items: list[ServiceProposal] = []


class ServiceProposalAcceptResponse(BaseModel):
    identifier: str | None = None
    url: str | None = None
    proposal_id: str


class CodeFinding(BaseModel):
    id: str = Field(default_factory=lambda: f"cf-{uuid.uuid4().hex[:12]}")
    fingerprint: str = ""
    rule_id: str = ""
    category: Literal[
        "gap", "bug-risk", "standardisation", "missing-test", "duplication", "dead-code"
    ] = "gap"
    severity: Literal["low", "medium", "high"] = "low"
    repo: str = ""
    unit_id: str = ""
    file: str = ""
    line: int = 0
    title: str = ""
    evidence: str = ""
    what_to_fix: str = ""
    suggested_ticket_title: str = ""
    suggested_ticket_description: str = ""
    status: Literal["pending", "approved", "dismissed"] = "pending"
    created_identifier: str | None = None
    dismiss_reason: str = ""
    sweep_run_id: str = ""
    first_seen_at: str = ""
    last_seen_at: str = ""
    seen_count: int = 1
    created_at: str = ""
    updated_at: str = ""


class CodeFindingListResponse(BaseModel):
    items: list[CodeFinding] = []


class CodeFindingApproveResponse(CodeFinding):
    identifier: str = ""


class CodeFindingDismissRequest(BaseModel):
    reason: str = ""


class CodeSuggestion(BaseModel):
    id: str
    title: str
    description: str = ""
    planning_benefit: str = ""
    affected_files: list[str] = []
    risk: str = "medium"
    effort: str = "M"
    rationale: str = ""
    priority_suggestion: int = 3
    status: str = "pending"
    created_at: str = ""
    created_identifier: str | None = None


class CodeSuggestionListResponse(BaseModel):
    items: list[CodeSuggestion] = []


class MarkerItem(BaseModel):
    repo: str
    file: str
    line: int
    marker: str
    text: str


class MarkerRepoCounts(BaseModel):
    real: int = 0
    suppressed: int = 0


class MarkerCounts(BaseModel):
    real: int = 0
    suppressed: int = 0
    by_marker: dict[str, int] = {}
    by_suppression: dict[str, int] = {}
    by_repo: dict[str, MarkerRepoCounts] = {}


class MarkerScanResponse(BaseModel):
    items: list[MarkerItem] = []
    count: int = 0
    suppressions: list[MarkerItem] = []
    counts: MarkerCounts = MarkerCounts()


class MarkerEmitResponse(BaseModel):
    scanned: int = 0
    created: list[dict] = []
    skipped_existing: int = 0


class CodeSuggestionAcceptResponse(BaseModel):
    identifier: str
    url: str | None = None
    suggestion_id: str


class CaptureSourceStatus(BaseModel):
    source: str
    last_run: str | None = None
    last_success: str | None = None
    items_captured: int = 0
    failures: int = 0
    status: str = "unknown"


class CaptureStatusResponse(BaseModel):
    items: list[CaptureSourceStatus] = []


class UxSuggestion(BaseModel):
    id: str
    title: str
    description: str = ""
    profile: str = DEFAULT_STORY_PROFILE
    screen: str = ""
    viewport: str = ""
    severity: Literal["high", "medium", "low"] = "medium"
    evidence_screenshot_ids: list[str] = Field(default_factory=list)
    component: str = ""
    standard: str = ""
    priority: int = 3
    source: str = "UX Designer"
    status: Literal["open", "accepted", "dismissed"] = "open"
    reason: str = ""
    created_at: str = ""
    updated_at: str = ""
    created_identifier: str | None = None
    created_url: str | None = None
    accepted_by: str = ""
    accepted_at: str = ""
    dismissed_by: str = ""
    dismissed_at: str = ""
    verification_status: str = ""
    verified: bool = False
    verification: dict = {}
    verification_evidence_capture_ids: list[str] = Field(default_factory=list)
    verification_baseline_capture_id: str = ""
    verification_post_capture_id: str = ""
    verification_reason: str = ""
    verification_story_id: str = ""
    verification_updated_at: str = ""


class UxSuggestionAcceptRequest(BaseModel):
    accepted_by: str | None = None


class UxSuggestionDismissRequest(BaseModel):
    reason: str = ""
    dismissed_by: str | None = None


class UxSuggestionListResponse(BaseModel):
    items: list[UxSuggestion] = []


class UxSuggestionCreateResponse(BaseModel):
    identifier: str
    url: str | None = None
    suggestion_id: str


RUNBOOK_PARAM_TYPES = frozenset({"string", "integer", "boolean", "enum"})


class RunbookParam(BaseModel):
    name: str
    type: str = "string"
    description: str = ""
    required: bool = True
    default: str | int | bool | None = None
    enum: list[str] = []

    @field_validator("name", mode="before")
    @classmethod
    def strip_param_name(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("param name must be a non-empty string")
        return value.strip()

    @field_validator("enum", mode="before")
    @classmethod
    def coerce_none_enum(cls, value):
        return [] if value is None else value

    @field_validator("type")
    @classmethod
    def validate_param_type(cls, value):
        if value not in RUNBOOK_PARAM_TYPES:
            raise ValueError("type must be one of boolean, enum, integer, string")
        return value

    @model_validator(mode="after")
    def validate_default(self):
        if self.type == "enum" and (
            not self.enum
            or any(not isinstance(value, str) or not value for value in self.enum)
        ):
            raise ValueError("enum param requires a non-empty list of string values")
        if self.default is None:
            return self
        if self.type == "integer" and (
            isinstance(self.default, bool) or not isinstance(self.default, int)
        ):
            raise ValueError("param default must be an integer")
        if self.type == "boolean" and not isinstance(self.default, bool):
            raise ValueError("param default must be a boolean")
        if self.type == "string" and not isinstance(self.default, str):
            raise ValueError("param default must be a string")
        if self.type == "enum" and (
            not isinstance(self.default, str) or self.default not in self.enum
        ):
            raise ValueError("enum param default must be one of the enum values")
        return self


class RunbookRollbackStep(BaseModel):
    name: str
    purpose: str = ""
    outputs: list[str] = []
    order: int = 0

    @field_validator("name", mode="before")
    @classmethod
    def strip_rollback_name(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("rollback step name must be a non-empty string")
        return value.strip()

    @field_validator("outputs", mode="before")
    @classmethod
    def coerce_none_rollback_outputs(cls, value):
        return [] if value is None else value


class WorkflowStep(BaseModel):
    id: str
    name: str
    purpose: str = ""
    outputs: list[str] = []
    research_only: bool = False
    order: int = 0
    params: list[RunbookParam] = []
    rollback: list[RunbookRollbackStep] = []
    schema_version: int = 1
    created_at: str = ""
    updated_at: str = ""

    @field_validator("outputs", "params", "rollback", mode="before")
    @classmethod
    def coerce_none_outputs(cls, value):
        return [] if value is None else value


class WorkflowStepCreateRequest(BaseModel):
    name: str = Field(..., min_length=1)
    purpose: str = Field(..., min_length=1)
    outputs: list[str] = []
    research_only: bool = False
    order: int = 0
    params: list[RunbookParam] = []
    rollback: list[RunbookRollbackStep] = []

    @field_validator("params", "rollback", mode="before")
    @classmethod
    def coerce_none_runbook_lists(cls, value):
        return [] if value is None else value

    @field_validator("name", "purpose", mode="before")
    @classmethod
    def strip_required_text(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("must be a non-empty string")
        return value.strip()

    @field_validator("outputs", mode="before")
    @classmethod
    def validate_outputs(cls, value):
        if not isinstance(value, list):
            raise ValueError("outputs must be a list")
        if any(not isinstance(output, str) or not output.strip() for output in value):
            raise ValueError("outputs entries must be non-empty strings")
        return [output.strip() for output in value]

    @field_validator("research_only", mode="before")
    @classmethod
    def validate_research_only(cls, value):
        if not isinstance(value, bool):
            raise ValueError("research_only must be a boolean")
        return value


class WorkflowStepUpdateRequest(BaseModel):
    name: str | None = None
    purpose: str | None = None
    outputs: list[str] | None = None
    research_only: bool | None = None
    order: int | None = None
    params: list[RunbookParam] | None = None
    rollback: list[RunbookRollbackStep] | None = None

    @field_validator("name", "purpose", mode="before")
    @classmethod
    def strip_optional_text(cls, value):
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("must be a non-empty string")
        return value.strip()

    @field_validator("outputs", mode="before")
    @classmethod
    def validate_optional_outputs(cls, value):
        if value is None:
            return None
        if not isinstance(value, list):
            raise ValueError("outputs must be a list")
        if any(not isinstance(output, str) or not output.strip() for output in value):
            raise ValueError("outputs entries must be non-empty strings")
        return [output.strip() for output in value]

    @field_validator("research_only", mode="before")
    @classmethod
    def validate_optional_research_only(cls, value):
        if value is None:
            return None
        if not isinstance(value, bool):
            raise ValueError("research_only must be a boolean")
        return value


class WorkflowStepListResponse(BaseModel):
    items: list[WorkflowStep]


class DesignReviewVersion(BaseModel):
    version: int
    decision: str
    rationale: str = ""
    author: str = ""
    created_at: str = ""


class DesignReview(BaseModel):
    id: str
    title: str
    profile: str = ""
    target: str = ""
    status: str = "proposed"
    decision: str = ""
    rationale: str = ""
    author: str = ""
    version: int = 1
    versions: list[DesignReviewVersion] = []
    created_at: str = ""
    updated_at: str = ""

    @field_validator("versions", mode="before")
    @classmethod
    def coerce_none_versions(cls, value):
        return [] if value is None else value


class DesignReviewCreateRequest(BaseModel):
    title: str
    profile: str = ""
    target: str = ""
    decision: str = ""
    rationale: str = ""
    author: str = ""


class DesignReviewUpdateRequest(BaseModel):
    title: str | None = None
    profile: str | None = None
    target: str | None = None
    status: str | None = None
    decision: str | None = None
    rationale: str | None = None
    author: str | None = None


class DesignReviewListResponse(BaseModel):
    items: list[DesignReview]


class DesignReviewHistoryResponse(BaseModel):
    id: str
    versions: list[DesignReviewVersion]


class DesignerReviewResult(BaseModel):
    screenshot_id: str
    action: str
    review_id: str = ""
    version: int = 0
    suggestion_count: int = 0
    error: str = ""


class DesignerReviewRunRequest(BaseModel):
    limit: int = 5
    force: bool = False
    profile: str | None = None
    screenshot_ids: list[str] | None = None


class DesignerReviewRunResponse(BaseModel):
    reviewed: int
    created: int
    updated: int
    skipped: int
    failed: int = 0
    results: list[DesignerReviewResult] = []
    errors: list[str] = []


class StoryFeatureClassifyRequest(BaseModel):
    dry_run: bool = False


class StoryFeatureClassifyResponse(BaseModel):
    classified: int = 0
    unclassified: int = 0
    inherited: int = 0
    by_feature: dict[str, int] = {}
    skipped_mapped: int = 0
    batch_full: bool = False
    profile_suggestions: dict[str, str] = {}


class StoryFeaturesResponse(BaseModel):
    mapping: dict[str, str] = {}


class StoryFeatureRollupItem(BaseModel):
    feature: str = ""
    done: int = 0
    total: int = 0


class StoryFeatureRollupResponse(BaseModel):
    features: list[StoryFeatureRollupItem] = []
    unclassified: StoryFeatureRollupItem = Field(
        default_factory=lambda: StoryFeatureRollupItem(feature="unclassified")
    )
    total_stories: int = 0
    done_stories: int = 0
    classified: int = 0
    unclassified_count: int = 0
    computed_at: str = ""
    stale_after_minutes: int = 15


class StoryFeatureStory(BaseModel):
    identifier: str = ""
    title: str = ""
    state: str = ""
    parent: str | None = None


class StoryFeatureStoriesResponse(BaseModel):
    items: list[StoryFeatureStory] = []


class FeatureCatalogEntry(BaseModel):
    key: str
    name: str
    description: str = ""
    status: str = "live"
    owning_agent: str = ""
    canonical_feature_key: str | None = None
    aliases: list[str] = []
    docs_slug: str | None = None
    docs_title: str | None = None
    routes: list[str] = []
    api_endpoints: list[str] = []
    done: int = 0
    total: int = 0
    last_updated: str | None = None
    source: str = "auto"


class FeatureCatalogListResponse(BaseModel):
    items: list[FeatureCatalogEntry] = []


class FeatureCatalogUpsertRequest(BaseModel):
    """Create or update a feature catalog entry (self-improving PO)."""

    key: str
    name: str | None = None
    description: str | None = None
    status: str | None = None
    owning_agent: str | None = None
    canonical_feature_key: str | None = None
    aliases: list[str] | None = None
    docs_slug: str | None = None
    routes: list[str] | None = None
    api_endpoints: list[str] | None = None


class IntentInfo(BaseModel):
    key: str
    label: str
    description: str = ""
    handled: bool = False


class IntentCatalogResponse(BaseModel):
    intents: list[IntentInfo]


class IntentRouteRequest(BaseModel):
    message: str
    history: list[ChatTurn] = []
    conversation_id: str | None = None


class IntentRouteResponse(BaseModel):
    intent: str
    routed_to: str
    answer: str
    sources: list[Source] = []
    actions: list[Action] = []
    conversation_id: str | None = None


class SecretUsage(BaseModel):
    namespace: str
    secret: str


class SecretItem(BaseModel):
    """Metadata-only secret entry serializing only name, version, and timestamps."""

    name: str = ""
    version: int = 0
    created_at: str = ""
    updated_at: str = ""


class SecretResponse(SecretItem):
    """Metadata-only single secret response serializing only metadata fields."""


class SecretsListResponse(BaseModel):
    """List response of metadata-only secret entries."""

    secrets: list[SecretItem] = []
    count: int = 0
    by_path: dict[str, int] = {}


# ─── User & role management models ─────────────

# ─── Request models ───


class CreateUserRequest(BaseModel):
    """Payload to create a user with optional initial group memberships."""

    email: str = Field(..., min_length=3, description="Email address for the new user.")
    temporary_password: str | None = None
    groups: list[str] = []
    message_action: Literal["SUPPRESS", "RESEND"] = "SUPPRESS"


class RoleAssignmentRequest(BaseModel):
    """Payload to add a user to or remove a user from a Cognito group."""

    username: str = Field(..., min_length=1, max_length=128)
    group_name: str = Field(
        ..., min_length=1, max_length=128, description="Cognito group used as a role."
    )
    action: Literal["add", "remove"] = "add"


# ─── Response models ───


class UserCreate(BaseModel):
    """Admin user create payload."""

    email: str
    name: str
    active: bool = True


class UserUpdate(BaseModel):
    """Admin user partial update payload."""

    email: str | None = None
    name: str | None = None
    active: bool | None = None


class UserRead(BaseModel):
    """Admin user read payload with ISO 8601 timestamp strings."""

    id: str
    email: str
    name: str
    active: bool = True
    created_at: str
    updated_at: str


class UserListItem(BaseModel):
    """A user in the admin list, including Cognito status and group memberships."""

    username: str = Field(..., min_length=1, max_length=128)
    email: str | None = None
    status: str = "CONFIRMED"
    enabled: bool = True
    groups: list[str] = []
    created_at: str | None = None
    last_modified_at: str | None = None


class UserListResponse(BaseModel):
    """Admin user list and total user count."""

    items: list[UserListItem | UserRead] = []
    total: int = 0


class AdminUserListItem(BaseModel):
    """Admin user list item with snake_case fields and ISO timestamps."""

    username: str = Field(..., min_length=1, max_length=128)
    email: str | None = None
    status: str = "CONFIRMED"
    enabled: bool = True
    groups: list[str] = []
    created_at: str | None = None
    updated_at: str | None = None


class AdminUserListResponse(BaseModel):
    """Admin user list response emitting {items: [...]}."""

    items: list[AdminUserListItem] = []
    total: int = 0


AdminUserItem = AdminUserListItem


class DeleteUserResponse(BaseModel):
    """Result of deleting a user."""

    username: str
    deleted: bool = True


class AdminDeleteUserResponse(DeleteUserResponse):
    """Result of deleting a user via the admin endpoint."""

    message: str | None = None


AdminDeleteUser = AdminDeleteUserResponse


class GroupListItem(BaseModel):
    """A Cognito group in the admin role list."""

    group_name: str = Field(..., min_length=1, max_length=128)
    description: str = ""
    precedence: int = 0
    created_at: str | None = None
    last_modified_at: str | None = None


class GroupListResponse(BaseModel):
    """Admin role list and total group count."""

    items: list[GroupListItem] = []
    total: int = 0


class Agent(BaseModel):
    """An agent in the team org chart."""

    id: str
    name: str
    role: str
    reports_to: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class AgentRegistryEntry(BaseModel):
    """An agent registry entry with ISO datetime timestamps and objectives."""

    id: str
    name: str
    role: str
    reports_to: str | None = None
    created_at: datetime
    updated_at: datetime
    objectives: list[dict[str, Any]] = []
    # COM-32 configurable registry schema (backward-compatible additions)
    agent_id: str | None = None
    responsibilities: list[str] = []
    parent_id: str | None = None
    profile_enabled: list[str] = []
    lessons_enabled: bool = True


class AgentRegistryListResponse(BaseModel):
    """List of agent registry entries with an items wrapper."""

    items: list[AgentRegistryEntry] = []


class AgentListResponse(BaseModel):
    """List of agents with an items wrapper."""

    items: list[Agent] = []


class Integration(BaseModel):
    """An integration record with ISO timestamp strings."""

    id: str
    app: str = "integration"
    name: str
    config: dict[str, Any] = {}
    status: str = "disconnected"
    created_at: str = ""
    updated_at: str = ""


class IntegrationCreateRequest(BaseModel):
    """Request to create an integration record."""

    id: str | None = None
    app: str = "integration"
    name: str
    config: dict[str, Any] = {}
    status: str = "disconnected"


class IntegrationCreateResponse(Integration):
    """Response returned after creating an integration."""


class IntegrationUpdateRequest(BaseModel):
    """Request to update an integration record."""

    name: str | None = None
    config: dict[str, Any] | None = None
    status: str | None = None


class IntegrationUpdateResponse(Integration):
    """Response returned after updating an integration."""


class IntegrationTestRequest(BaseModel):
    """Request to test an integration connection."""

    id: str | None = None
    config: dict[str, Any] = {}


class IntegrationTestResponse(BaseModel):
    """Response returned after testing an integration."""

    id: str
    success: bool = False
    message: str = ""
    details: dict[str, Any] = {}
    tested_at: str = ""


class IntegrationDisconnectRequest(BaseModel):
    """Request to disconnect an integration."""

    id: str | None = None
    reason: str = ""


class IntegrationDisconnectResponse(BaseModel):
    """Response returned after disconnecting an integration."""

    id: str
    disconnected: bool = True
    status: str = "disconnected"
    disconnected_at: str = ""


class IntegrationCreate(BaseModel):
    """Request payload to create an integration record."""

    app: str = "integrations"
    name: str
    config: dict[str, Any] = Field(default_factory=dict)
    status: str = "active"


class IntegrationUpdate(BaseModel):
    """Request payload to update an integration record."""

    name: str | None = None
    config: dict[str, Any] | None = None
    status: str | None = None


class IntegrationRead(BaseModel):
    """Stored integration record with ISO 8601 timestamp strings."""

    id: str
    app: str
    name: str
    config: dict[str, Any] = Field(default_factory=dict)
    status: str = "active"
    created_at: str = ""
    updated_at: str = ""

    @field_validator("created_at", "updated_at")
    @classmethod
    def validate_iso_timestamps(cls, value: str) -> str:
        if not value:
            return value
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            raise ValueError("must be an ISO 8601 timestamp") from exc
        return value


class IntegrationListResponse(BaseModel):
    """List of integration records with an items wrapper."""

    items: list[IntegrationRead] = Field(default_factory=list)


# ─── Scope change intake (COM-966) ───


class ScopeChangeIntakeCreate(BaseModel):
    """Request body for creating a scope change intake request."""

    requester: str = Field(..., min_length=1, max_length=200)
    profile_id: str = Field(..., min_length=1, max_length=100)
    change_type: Literal["add", "modify", "remove"]
    focus_areas: list[str] = Field(default_factory=list)
    rationale: str = Field(..., min_length=1, max_length=5000)
    acceptance_criteria: str = Field(..., min_length=1, max_length=5000)


class ScopeChangeIntakeRequest(BaseModel):
    """A persisted scope change intake request."""

    id: str
    requester: str
    profile_id: str
    change_type: Literal["add", "modify", "remove"]
    focus_areas: list[str] = Field(default_factory=list)
    rationale: str
    acceptance_criteria: str
    status: Literal[
        "pending_approval", "under_review", "approved", "applied", "rejected"
    ]
    submitted_by: str
    correlation_id: str | None = None
    created_at: str
    updated_at: str
    is_admin_submission: bool = False
    reviewer: str | None = None
    reviewers: list[str] = Field(default_factory=list)
    required_approvals: int = 1
    approval_status: str = "pending"
    approvals: list[dict] = Field(default_factory=list)
    sign_off: dict | None = None
    approved_by: str | None = None
    approved_at: str | None = None
    rejected_by: str | None = None
    rejected_at: str | None = None
    rejection_rationale: str = ""
    applied_by: str | None = None
    applied_at: str | None = None
    history: list[dict] = Field(default_factory=list)


class ScopeChangeIntakeAssignReviewersRequest(BaseModel):
    """Request body to assign reviewers to an intake request."""

    reviewers: list[str] = Field(default_factory=list)
    reviewer: str | None = None
    actor: str = "admin"
    required_approvals: int | None = None
    note: str | None = None


class ScopeChangeIntakeReviewRequest(BaseModel):
    """Request body for a reviewer approval or rejection decision."""

    reviewer: str | None = None
    rationale: str | None = None
    note: str | None = None
    actor: str | None = None


class ScopeChangeIntakeTransitionRequest(BaseModel):
    """Request body for a generic intake workflow transition."""

    to_status: str
    reviewer: str | None = None
    rationale: str | None = None
    actor: str | None = None


class ScopeChangeIntakeApplyRequest(BaseModel):
    """Request body for applying an approved intake request."""

    actor: str = "admin"


class ScopeChangeIntakeListResponse(BaseModel):
    """List response for scope change intake requests."""

    items: list[ScopeChangeIntakeRequest] = Field(default_factory=list)
    total: int = 0


class GovernanceDriftItem(BaseModel):
    kind: Literal["added", "removed", "changed"]
    story_id: str
    field: str | None = None
    old_value: Any = None
    new_value: Any = None
    timestamp: str
    audit_ref: str | None = None


class GovernanceDriftResponse(BaseModel):
    has_snapshot: bool
    snapshot_id: str | None = None
    snapshot_created_at: str | None = None
    items: list[GovernanceDriftItem] = []


class GovernanceSnapshotResponse(BaseModel):
    id: str
    created_at: str
    story_count: int


# ─── Cross-epic dependency records (COM-258) ───

CrossEpicDependencyStatus = Literal["open", "in_progress", "blocked", "resolved"]

_DEPENDENCY_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("source_epic", ("source", "from_epic")),
    ("target_epic", ("target", "to_epic")),
)


def _map_dependency_aliases(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    mapped = dict(data)
    for canonical, aliases in _DEPENDENCY_ALIASES:
        if canonical not in mapped:
            for alias in aliases:
                if alias in mapped:
                    mapped[canonical] = mapped.pop(alias)
                    break
        for alias in aliases:
            mapped.pop(alias, None)
    return mapped


class CrossEpicDependencyCreate(BaseModel):
    """Request payload to create a cross-epic dependency record."""

    model_config = ConfigDict(extra="forbid")

    source_epic: str = Field(..., min_length=1, max_length=200)
    target_epic: str = Field(..., min_length=1, max_length=200)
    source_story: str | None = Field(default=None, max_length=200)
    target_story: str | None = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=4000)
    status: CrossEpicDependencyStatus = "open"
    owner: str | None = Field(default=None, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def _accept_aliases(cls, value: Any) -> Any:
        return _map_dependency_aliases(value)

    @model_validator(mode="after")
    def _validate_dependency(self) -> "CrossEpicDependencyCreate":
        self.source_epic = self.source_epic.strip()
        self.target_epic = self.target_epic.strip()
        if not self.source_epic:
            raise ValueError("source_epic must not be empty")
        if not self.target_epic:
            raise ValueError("target_epic must not be empty")
        if self.source_epic == self.target_epic:
            raise ValueError("source_epic and target_epic must differ")
        for name in ("source_story", "target_story", "owner"):
            value = getattr(self, name)
            if isinstance(value, str):
                setattr(self, name, value.strip() or None)
        self.description = self.description.strip()
        return self


class CrossEpicDependencyUpdate(BaseModel):
    """Request payload to update a cross-epic dependency record."""

    model_config = ConfigDict(extra="forbid")

    source_epic: str | None = Field(default=None, max_length=200)
    target_epic: str | None = Field(default=None, max_length=200)
    source_story: str | None = Field(default=None, max_length=200)
    target_story: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    status: CrossEpicDependencyStatus | None = None
    owner: str | None = Field(default=None, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def _accept_aliases(cls, value: Any) -> Any:
        return _map_dependency_aliases(value)

    @model_validator(mode="after")
    def _validate_update(self) -> "CrossEpicDependencyUpdate":
        fields = self.model_fields_set
        if not fields:
            raise ValueError("at least one field must be provided")
        for name in ("source_epic", "target_epic"):
            if name in fields:
                value = getattr(self, name)
                if value is None or not value.strip():
                    raise ValueError(f"{name} must not be empty")
                setattr(self, name, value.strip())
        if (
            "source_epic" in fields
            and "target_epic" in fields
            and self.source_epic == self.target_epic
        ):
            raise ValueError("source_epic and target_epic must differ")
        if "status" in fields and self.status is None:
            raise ValueError("status must not be null")
        for name in ("source_story", "target_story", "owner"):
            if name in fields:
                value = getattr(self, name)
                if isinstance(value, str):
                    setattr(self, name, value.strip() or None)
        if "description" in fields:
            if self.description is None:
                self.description = ""
            else:
                self.description = self.description.strip()
        return self


class CrossEpicDependency(BaseModel):
    """A stored cross-epic dependency record."""

    id: str
    source_epic: str
    target_epic: str
    source_story: str | None = None
    target_story: str | None = None
    description: str = ""
    status: CrossEpicDependencyStatus = "open"
    owner: str | None = None
    created_at: str
    updated_at: str
    created_by: str | None = None
    updated_by: str | None = None


class CrossEpicDependencyListResponse(BaseModel):
    """List of cross-epic dependency records."""

    items: list[CrossEpicDependency] = []
    total: int = 0
