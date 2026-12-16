from pydantic import BaseModel, Field


class MonthlyLeadCount(BaseModel):
    month: str
    count: int = 0


class AnalyticsResponse(BaseModel):
    leads_per_month: list[MonthlyLeadCount] = Field(default_factory=list)
    response_time_ms: float | None = None
    lead_response_time_hours: float | None = None
    portfolio_value: float | None = None
    portfolio_currency: str = "EUR"
    generated_at: str
    degraded: list[str] = Field(default_factory=list)
