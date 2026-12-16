from typing import Literal

from pydantic import BaseModel


class CronJobConfig(BaseModel):
    name: str
    cron_expr: str
    timezone: str = "Asia/Hong_Kong"
    enabled: bool = True
    target_type: Literal["http", "service_command"]
    target: str
    reporting_medium: Literal["telegram", "email", "none"] = "telegram"
    reporting_target: str | None = None
    last_run_at: str | None = None
    last_status: str | None = None
    last_duration_ms: int | None = None
    created_at: str
    updated_at: str


class CronJobListResponse(BaseModel):
    items: list[CronJobConfig]


class JobUpdateRequest(BaseModel):
    cron_expr: str
    timezone: str = "Asia/Hong_Kong"
    target_type: Literal["http", "service_command"]
    target: str
    reporting_medium: Literal["telegram", "email", "none"] = "telegram"
    reporting_target: str | None = None
    enabled: bool = True


class CronPreviewRequest(BaseModel):
    cron_expr: str
    timezone: str = "Asia/Hong_Kong"


class CronPreviewResponse(BaseModel):
    cron_expr: str
    timezone: str
    description: str
    next_runs: list[str] = []


class EnableRequest(BaseModel):
    enabled: bool


class JobUpdateResponse(BaseModel):
    job: CronJobConfig


class ErrorResponse(BaseModel):
    detail: str


class DispatchResponse(BaseModel):
    job: str
    status: str
    last_run_at: str | None = None
    last_duration_ms: int | None = None
    report_status: str | None = None
    body: dict | None = None
    error: str | None = None
