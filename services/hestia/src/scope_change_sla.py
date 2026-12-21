"""Compute SLA clocks for scope change requests without mutating them."""

import os
from datetime import datetime, timedelta, timezone
from math import isfinite

DEFAULT_SUBMITTED_SLA_HOURS = 24.0
DEFAULT_REVIEW_SLA_HOURS = 48.0
SLA_HOURS_BY_STATUS = {
    "Submitted": DEFAULT_SUBMITTED_SLA_HOURS,
    "Under Review": DEFAULT_REVIEW_SLA_HOURS,
}
CLOSED_STATUSES = {"Approved", "Rejected", "Withdrawn"}
ACTIVE_STATUSES = {"Submitted", "Under Review"}
LEGACY_STATUS_MAP = {
    "pending": "Submitted",
    "approved": "Approved",
    "rejected": "Rejected",
}
_SLA_ENV_BY_STATUS = {
    "Submitted": "SCOPE_CHANGE_SLA_SUBMITTED_HOURS",
    "Under Review": "SCOPE_CHANGE_SLA_REVIEW_HOURS",
}


def normalize_status(status: str) -> str:
    value = status.strip()
    return LEGACY_STATUS_MAP.get(value.lower(), value)


def sla_hours_for_status(status: str) -> float | None:
    status = normalize_status(status)
    default = SLA_HOURS_BY_STATUS.get(status)
    if default is None:
        return None
    try:
        hours = float(os.getenv(_SLA_ENV_BY_STATUS[status], str(default)))
    except ValueError:
        return default
    return hours if isfinite(hours) and hours > 0 else default


def _as_utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_dt(value: object) -> datetime | None:
    if isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return _as_utc(value) if isinstance(value, datetime) else None


def compute_sla_clock(request: dict, now: datetime | None = None) -> dict:
    status = normalize_status(str(request.get("status", "")))
    now = _as_utc(now) if now is not None else datetime.now(timezone.utc)
    created = _parse_dt(request.get("created_at")) or _parse_dt(
        request.get("requested_at")
    )
    submitted = _parse_dt(request.get("submitted_at"))
    review_started = _parse_dt(request.get("review_started_at"))
    reviewed = _parse_dt(request.get("reviewed_at"))
    status_changed = _parse_dt(request.get("status_changed_at"))
    updated = _parse_dt(request.get("updated_at"))

    entered_at = status_changed
    if entered_at is None:
        if status == "Draft":
            entered_at = created
        elif status == "Submitted":
            entered_at = submitted or updated or created
        elif status == "Under Review":
            entered_at = review_started or submitted or updated or created
        elif status in CLOSED_STATUSES:
            entered_at = reviewed or updated or created
    elapsed = max(0.0, (now - entered_at).total_seconds()) if entered_at else 0.0
    elapsed_hours = round(elapsed / 3600, 2)

    state_times = {
        "Draft": (created, submitted),
        "Submitted": (
            submitted,
            review_started or reviewed or (now if status == "Submitted" else None),
        ),
        "Under Review": (
            review_started,
            reviewed or (now if status == "Under Review" else None),
        ),
    }
    state_durations = {
        state: max(0, int((end - start).total_seconds()))
        for state, (start, end) in state_times.items()
        if start is not None and end is not None
    }
    cycle_end = reviewed or (now if status in ACTIVE_STATUSES else None)
    total_cycle_seconds = (
        max(0, int((cycle_end - created).total_seconds()))
        if created and cycle_end
        else 0
    )

    threshold = sla_hours_for_status(status)
    due = entered_at + timedelta(hours=threshold) if entered_at and threshold else None
    overdue = due is not None and now > due
    sla_status = "closed" if status in CLOSED_STATUSES else "not_applicable"
    sla_hours = None
    if due is not None and threshold is not None:
        sla_status = "overdue" if overdue else "on_track"
        sla_hours = int(threshold) if threshold.is_integer() else threshold

    return {
        "status_changed_at": request.get("status_changed_at"),
        "submitted_at": request.get("submitted_at"),
        "review_started_at": request.get("review_started_at"),
        "time_in_state_seconds": int(elapsed),
        "time_in_state_hours": elapsed_hours,
        "status_age_seconds": int(elapsed),
        "status_age_hours": elapsed_hours,
        "state_durations_seconds": state_durations,
        "total_cycle_seconds": total_cycle_seconds,
        "sla_hours": sla_hours,
        "sla_due_at": due.isoformat() if due else None,
        "sla_status": sla_status,
        "seconds_overdue": max(0, int((now - due).total_seconds())) if due else 0,
        "overdue": overdue,
        "escalation_flag": overdue,
        "escalated": overdue,
    }


def with_sla_clock(request: dict, now: datetime | None = None) -> dict:
    return {**request, **compute_sla_clock(request, now)}
