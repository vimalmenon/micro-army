from datetime import datetime
from typing import Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class HealthResponse(BaseModel):
    service: str = "hestia"
    status: str = "healthy"


class ScheduleUpdateRequest(BaseModel):
    cron_expr: str
    timezone: str = "Asia/Hong_Kong"
    target_type: Literal["http", "service_command"]
    target: str
    reporting_medium: Literal["telegram", "email", "none"] = "telegram"
    reporting_target: str | None = None
    enabled: bool = True


class SchedulePreviewRequest(BaseModel):
    cron_expr: str
    timezone: str = "Asia/Hong_Kong"


class SchedulePreviewResponse(BaseModel):
    cron_expr: str
    timezone: str
    description: str
    next_runs: list[str] = []


class ScheduleEnableRequest(BaseModel):
    enabled: bool


# ─── Messages ────────────────────────────────


class MessageDetail(BaseModel):
    id: str
    app: str
    name: str
    email: str
    message: str
    read: bool = False
    created_at: str


class MessageListResponse(BaseModel):
    messages: list[MessageDetail]
    count: int


class MessageUpdateResponse(BaseModel):
    id: str
    read: bool


class MessageDeleteResponse(BaseModel):
    id: str


# ─── Portfolio ───────────────────────────────


class PortfolioHolding(BaseModel):
    """A single holding in the stock portfolio."""

    ticker: str
    name: str
    shares: float
    price: float
    change_pct: float
    change_dollar: float
    total_value: float
    total_pnl: float

    # Gold and other non-equity positions carry quantities that are not "shares"
    # (500 grams of bullion), so the UI needs a label for the quantity cell.
    unit: str = "shares"

    # Optional purchase price per unit. Present only where the cost basis is
    # actually known; the UI leaves the cost/return columns blank otherwise
    # rather than inventing a basis for holdings we have no purchase price for.
    cost_basis: float | None = None
    # Total amount originally invested (cost_basis × quantity), i.e. what the
    # position cost, not what it is worth today.
    cost_value: float | None = None
    total_return: float | None = None
    total_return_pct: float | None = None


class PortfolioResponse(BaseModel):
    """Response for the portfolio endpoint."""

    holdings: list[PortfolioHolding]
    total_value: float
    total_pnl: float
    updated_at: str
    market_open: bool | None = None


# ─── Blocked story questions ─────────────────


class QuestionOption(BaseModel):
    """A selectable answer option for a blocked story question."""

    label: str
    recommended: bool = False


class ClarificationQuestion(BaseModel):
    """A grooming question with optional answers and a recommendation."""

    question: str
    options: list[QuestionOption] = Field(default_factory=list)
    allow_other: bool = True
    recommended: str | bool | None = None

    @property
    def text(self) -> str:
        return self.question


class BlockedQuestion(BaseModel):
    """A structured question asked of the owner for a blocked story."""

    id: str
    text: str
    options: list[QuestionOption] = Field(default_factory=list)
    allow_other: bool = True
    asked_at: str
    asked_by: str


class BlockedQuestionsPayload(BaseModel):
    """The blocked_questions specs KV document for a story."""

    blocked_questions: list[BlockedQuestion] = Field(default_factory=list)


class BlockedQuestionsRequest(BaseModel):
    """Request body for POST /internal/stories/{id}/questions."""

    questions: list[BlockedQuestion] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None

    @field_validator("created_at", "updated_at")
    @classmethod
    def _validate_timestamp(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("must be an ISO 8601 timestamp") from exc
        return value


QuestionsRequest = BlockedQuestionsRequest
StoryQuestionsRequest = BlockedQuestionsRequest


class AnswerPayload(BaseModel):
    """Owner answer to a blocked question: an option_id or free text."""

    model_config = ConfigDict(populate_by_name=True)

    option_id: str | None = None
    free_text: str | None = Field(
        default=None,
        validation_alias=AliasChoices("free_text", "text", "answer"),
    )

    @model_validator(mode="after")
    def _require_option_or_free_text(self) -> "AnswerPayload":
        if not self.option_id and not (self.free_text and self.free_text.strip()):
            raise ValueError("Either option_id or free text must be provided")
        return self


class AnswerRequest(BaseModel):
    option_id: str | None = None
    text: str | None = None

    @model_validator(mode="after")
    def _require_exactly_one_answer(self) -> "AnswerRequest":
        if bool(self.option_id) == bool(self.text and self.text.strip()):
            raise ValueError("Exactly one of option_id or text must be provided")
        return self


Question = BlockedQuestion
QuestionAnswerPayload = AnswerPayload
