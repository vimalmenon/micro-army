from typing import Literal

from pydantic import BaseModel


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
