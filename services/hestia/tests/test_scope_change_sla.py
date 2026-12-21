from datetime import datetime, timedelta, timezone

import pytest
from scope_change_sla import compute_sla_clock, sla_hours_for_status, with_sla_clock

NOW = datetime(2026, 1, 3, 12, tzinfo=timezone.utc)


def _hours_ago(hours):
    return (NOW - timedelta(hours=hours)).isoformat()


@pytest.fixture(autouse=True)
def default_thresholds(monkeypatch):
    monkeypatch.delenv("SCOPE_CHANGE_SLA_SUBMITTED_HOURS", raising=False)
    monkeypatch.delenv("SCOPE_CHANGE_SLA_REVIEW_HOURS", raising=False)


def test_submitted_overdue_and_age():
    clock = compute_sla_clock(
        {"status": "Submitted", "submitted_at": _hours_ago(25)}, NOW
    )

    assert clock["overdue"] is clock["escalation_flag"] is clock["escalated"] is True
    assert clock["sla_status"] == "overdue"
    assert clock["sla_due_at"] == _hours_ago(1)
    assert clock["sla_hours"] == 24
    assert clock["seconds_overdue"] == 3600
    assert clock["time_in_state_seconds"] == clock["status_age_seconds"] == 90000
    assert clock["time_in_state_hours"] == clock["status_age_hours"] == 25.0
    assert clock["state_durations_seconds"] == {"Submitted": 90000}


@pytest.mark.parametrize("hours, overdue", [(47, False), (48, False), (49, True)])
def test_under_review_uses_its_own_deadline(hours, overdue):
    clock = compute_sla_clock(
        {
            "status": "Under Review",
            "submitted_at": _hours_ago(70),
            "review_started_at": _hours_ago(hours),
        },
        NOW,
    )

    assert clock["overdue"] is overdue
    assert clock["sla_status"] == ("overdue" if overdue else "on_track")
    assert clock["sla_due_at"] == _hours_ago(hours - 48)
    assert clock["state_durations_seconds"]["Under Review"] == hours * 3600


@pytest.mark.parametrize("status", ["Draft", "Approved", "Rejected", "Withdrawn"])
def test_inactive_statuses_never_escalate(status):
    clock = compute_sla_clock({"status": status, "created_at": _hours_ago(120)}, NOW)

    assert clock["sla_status"] == ("not_applicable" if status == "Draft" else "closed")
    assert clock["overdue"] is clock["escalation_flag"] is clock["escalated"] is False
    assert clock["sla_hours"] is clock["sla_due_at"] is None
    assert clock["seconds_overdue"] == 0


def test_completed_state_durations_and_cycle_are_fixed():
    clock = compute_sla_clock(
        {
            "status": "Approved",
            "created_at": _hours_ago(10),
            "submitted_at": _hours_ago(9),
            "review_started_at": _hours_ago(7),
            "reviewed_at": _hours_ago(4),
        },
        NOW,
    )

    assert clock["state_durations_seconds"] == {
        "Draft": 3600,
        "Submitted": 7200,
        "Under Review": 10800,
    }
    assert clock["total_cycle_seconds"] == 21600
    assert clock["status_age_hours"] == 4.0


def test_legacy_status_and_timestamp_fallbacks():
    clock = compute_sla_clock(
        {
            "status": " PENDING ",
            "created_at": "invalid",
            "requested_at": "2026-01-02T09:00:00Z",
            "updated_at": "2026-01-02T11:00:00",
        },
        NOW.replace(tzinfo=None),
    )

    assert clock["overdue"] is True
    assert clock["total_cycle_seconds"] == 27 * 3600
    assert clock["sla_due_at"] == _hours_ago(1)
    assert clock["submitted_at"] is None
    assert compute_sla_clock({"status": "approved"}, NOW)["sla_status"] == "closed"

    missing = compute_sla_clock({"status": "Submitted"}, NOW)
    assert missing["sla_status"] == "not_applicable"
    assert missing["time_in_state_seconds"] == 0


def test_state_change_takes_precedence_and_future_ages_are_clamped():
    clock = compute_sla_clock(
        {
            "status": "Submitted",
            "submitted_at": _hours_ago(-2),
            "status_changed_at": _hours_ago(-1),
        },
        NOW,
    )

    assert clock["sla_due_at"] == _hours_ago(-25)
    assert clock["time_in_state_seconds"] == 0
    assert clock["state_durations_seconds"] == {"Submitted": 0}


def test_env_overrides_and_copy(monkeypatch):
    monkeypatch.setenv("SCOPE_CHANGE_SLA_SUBMITTED_HOURS", "1.5")
    monkeypatch.setenv("SCOPE_CHANGE_SLA_REVIEW_HOURS", "3")
    request = {"status": "Submitted", "submitted_at": _hours_ago(2)}
    original = request.copy()

    enriched = with_sla_clock(request, NOW)

    assert enriched["overdue"] is True
    assert enriched["sla_hours"] == 1.5
    assert enriched["sla_due_at"] == _hours_ago(0.5)
    assert sla_hours_for_status("Under Review") == 3
    assert request == original


@pytest.mark.parametrize("value", ["invalid", "0", "-1", "nan", "inf"])
def test_invalid_thresholds_fall_back_to_default(monkeypatch, value):
    monkeypatch.setenv("SCOPE_CHANGE_SLA_REVIEW_HOURS", value)
    assert sla_hours_for_status("Under Review") == 48
