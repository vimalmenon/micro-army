from datetime import datetime, timezone

import pytest
from cron_validation import (
    build_cron_preview,
    describe_cron_expr,
    next_fire_times,
    validate_cron_expr,
    validate_target,
    validate_timezone,
)


def test_validate_cron_expr() -> None:
    """Cron expressions are validated for field count and syntax."""
    assert validate_cron_expr("0 */12 * * *") is None
    assert validate_cron_expr("0 * * * * *")
    assert validate_cron_expr("0 25 * * *")
    assert validate_cron_expr("not a cron")
    assert validate_cron_expr("60 * * * *")
    assert "never fires" in validate_cron_expr("0 0 31 2 *")
    assert "never fires" in validate_cron_expr("0 0 30 2 *")


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("0 * * * *", "Every hour"),
        ("0 6 * * *", "Every day at 06:00"),
        ("0 */12 * * *", "Every 12 hours"),
        ("30 */6 * * *", "Every 6 hours at minute 30"),
        ("15 9 * * 1-5", "Weekdays at 09:15"),
        ("0 0 1 * *", "At 00:00 on day 1 of every month"),
        ("*/15 * * * *", "Every 15 minutes"),
    ],
)
def test_describe_cron_expr(expr: str, expected: str) -> None:
    assert describe_cron_expr(expr) == expected


def test_describe_cron_expr_fallback() -> None:
    assert describe_cron_expr("5 4 2 3 6").startswith("At minute")


def test_next_fire_times() -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    runs = next_fire_times("0 6 * * *", "Asia/Hong_Kong", now=now)
    assert len(runs) == 5
    assert all("+08:00" in run for run in runs)
    assert runs == sorted(runs)
    assert len(next_fire_times("0 6 * * *", "UTC", now=now)) == 5


def test_next_fire_times_rejects_invalid_and_never_fire() -> None:
    with pytest.raises(ValueError):
        next_fire_times("invalid", "UTC")
    with pytest.raises(ValueError, match="never fires"):
        next_fire_times("0 0 31 2 *", "UTC")


def test_build_cron_preview() -> None:
    preview = build_cron_preview("0 6 * * *", "UTC")
    assert preview["cron_expr"] == "0 6 * * *"
    assert preview["description"] == "Every day at 06:00"
    assert len(preview["next_runs"]) == 5
    with pytest.raises(ValueError, match="unsupported timezone"):
        build_cron_preview("0 6 * * *", "America/New_York")
    with pytest.raises(ValueError):
        build_cron_preview("invalid", "UTC")


def test_validate_timezone() -> None:
    """Only supported timezone names are accepted."""
    assert validate_timezone("Asia/Hong_Kong") is None
    assert validate_timezone("UTC") is None
    assert validate_timezone("America/New_York")
    assert validate_timezone("")


def test_validate_target() -> None:
    """Targets are validated against their target-type allowlists."""
    for command in (
        "classify_story_features",
        "grooming_pass",
        "mnemosyne_backup",
        "mnemosyne_restore_check",
        "oracle_parameter_review",
        "scope_allocation_proposal",
        "code_analysis_sweep",
        "qa_feature_scan",
        "site_review_home",
        "site_review_vimalmenon",
        "suggest_next_refresh",
        "ux_story_generator",
        "daily_digest",
        "agent_lessons_digest",
        "agent_self_improvement_daily",
        "agent_self_improvement_alerts",
        "health_alert_check",
        "story_finisher",
        "ai_po_digest",
        "weight_check_reminder",
        "weekly_backup_check",
    ):
        assert validate_target("service_command", command) is None
    assert validate_target("service_command", "rm -rf /")
    assert (
        validate_target(
            "http",
            "http://hermes.microservices.svc.cluster.local:8000/send",
        )
        is None
    )
    assert validate_target("http", "http://evil.example.com/x")
    assert validate_target("bogus", "x")
