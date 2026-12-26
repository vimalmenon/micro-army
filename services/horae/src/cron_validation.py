from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from croniter import CroniterBadCronError, CroniterBadDateError, croniter

TIMEZONE_ALLOWLIST: frozenset[str] = frozenset({"Asia/Hong_Kong", "UTC"})
NEVER_FIRES_ERROR = "cron expression never fires"
SERVICE_COMMAND_ALLOWLIST: frozenset[str] = frozenset(
    {
        "classify_story_features",
        "scope_drift_report",
        "scope_profile_health",
        "backlog_cleanup_report",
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
    }
)
HTTP_TARGET_ALLOWLIST: tuple[str, ...] = (
    "http://hermes.microservices.svc.cluster.local:8000",
    "http://iris.microservices.svc.cluster.local:8000",
)


def validate_cron_expr(expr: str) -> str | None:
    """Validate a five-field cron expression."""
    if len(expr.split()) != 5:
        return "cron expression must contain exactly 5 fields"
    try:
        iterator = croniter(
            expr, datetime.now(timezone.utc), max_years_between_matches=10
        )
        if iterator.get_next(datetime) is None:
            return NEVER_FIRES_ERROR
    except CroniterBadDateError:
        return NEVER_FIRES_ERROR
    except (CroniterBadCronError, ValueError) as exc:
        return f"invalid cron expression: {exc}"
    return None


def describe_cron_expr(expr: str) -> str:
    """Return a human-readable description of a five-field cron expression."""
    fields = expr.split()
    if len(fields) != 5:
        return f"At minute {expr}"
    minute, hour, dom, month, dow = fields

    if minute == "0" and hour == "*" and dom == month == dow == "*":
        return "Every hour"
    if minute == "*" and hour == "*" and dom == month == dow == "*":
        return "Every minute"
    if (
        minute.startswith("*/")
        and minute[2:].isdigit()
        and hour == "*"
        and dom == month == dow == "*"
    ):
        return f"Every {minute[2:]} minutes"
    if (
        minute == "0"
        and hour.startswith("*/")
        and hour[2:].isdigit()
        and dom == month == dow == "*"
    ):
        return f"Every {hour[2:]} hours"
    if (
        minute.isdigit()
        and hour.startswith("*/")
        and hour[2:].isdigit()
        and dom == month == dow == "*"
    ):
        return f"Every {hour[2:]} hours at minute {int(minute):02d}"

    def numeric(value: str) -> bool:
        return value.isdigit()

    def time_text(hour_value: str, minute_value: str) -> str:
        return f"{int(hour_value):02d}:{int(minute_value):02d}"

    def times_text(hour_value: str) -> str:
        values = []
        for item in hour_value.split(","):
            if "-" in item:
                start, end = item.split("-", 1)
                if numeric(start) and numeric(end):
                    values.append(
                        f"{time_text(start, minute)}-{time_text(end, minute)}"
                    )
            elif numeric(item):
                values.append(time_text(item, minute))
        return ", ".join(values)

    if numeric(minute) and numeric(hour) and dom == month == dow == "*":
        times = times_text(hour)
        return f"Every day at {times}"
    if numeric(minute) and hour == "*" and dom == month == dow == "*":
        return f"Every hour at minute {int(minute):02d}"

    if numeric(minute) and dom == month == "*":
        times = times_text(hour)
        if dow == "1-5":
            return f"Weekdays at {times}"
        if dow != "*" and times:
            day_names = (
                "Sunday",
                "Monday",
                "Tuesday",
                "Wednesday",
                "Thursday",
                "Friday",
                "Saturday",
            )
            days = []
            for item in dow.split(","):
                if "-" in item:
                    start, end = item.split("-", 1)
                    if start.isdigit() and end.isdigit():
                        days.extend(
                            day_names[index % 7]
                            for index in range(int(start), int(end) + 1)
                        )
                elif item.isdigit():
                    days.append(day_names[int(item) % 7])
            if days:
                return f"At {times} on {', '.join(days)}"

    if numeric(minute) and numeric(hour) and numeric(dom) and dow == "*":
        if month == "*":
            return f"At {time_text(hour, minute)} on day {dom} of every month"
        month_names = (
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        )
        months = []
        for item in month.split(","):
            if item.isdigit() and 1 <= int(item) <= 12:
                months.append(month_names[int(item) - 1])
            else:
                months.append(item.title())
        return f"At {time_text(hour, minute)} on day {dom} of {', '.join(months)}"

    return (
        f"At minute {minute} of hour {hour}, day of month {dom}, "
        f"month {month}, day of week {dow}"
    )


cron_description = describe_cron_expr


def next_fire_times(
    expr: str,
    timezone_name: str,
    count: int = 5,
    now: datetime | None = None,
) -> list[str]:
    """Return the next cron fire times in the requested timezone."""
    error = validate_timezone(timezone_name)
    if error:
        raise ValueError(error)
    error = validate_cron_expr(expr)
    if error:
        raise ValueError(error)

    tz = ZoneInfo(timezone_name)
    base = now if now is not None else datetime.now(tz)
    base = base.replace(tzinfo=tz) if base.tzinfo is None else base.astimezone(tz)
    try:
        iterator = croniter(expr, base, max_years_between_matches=10)
        result = []
        for _ in range(max(1, min(count, 10))):
            next_dt = iterator.get_next(datetime)
            if next_dt.tzinfo is None:
                next_dt = next_dt.replace(tzinfo=tz)
            result.append(next_dt.isoformat())
        return result
    except CroniterBadDateError as exc:
        raise ValueError(NEVER_FIRES_ERROR) from exc
    except (CroniterBadCronError, ValueError) as exc:
        raise ValueError(f"invalid cron expression: {exc}") from exc


def build_cron_preview(
    expr: str,
    timezone_name: str,
    count: int = 5,
    now: datetime | None = None,
) -> dict:
    """Build the cron description and upcoming fire times."""
    error = validate_timezone(timezone_name)
    if error:
        raise ValueError(error)
    error = validate_cron_expr(expr)
    if error:
        raise ValueError(error)
    return {
        "cron_expr": expr,
        "timezone": timezone_name,
        "description": describe_cron_expr(expr),
        "next_runs": next_fire_times(expr, timezone_name, count=count, now=now),
    }


def validate_timezone(tz: str) -> str | None:
    """Validate a timezone against the supported allowlist."""
    if tz not in TIMEZONE_ALLOWLIST:
        return f"unsupported timezone: {tz}"
    return None


def validate_target(target_type: str, target: str) -> str | None:
    """Validate a target against its target-type allowlist."""
    if target_type == "service_command":
        if target not in SERVICE_COMMAND_ALLOWLIST:
            return f"unsupported service command: {target}"
        return None
    if target_type == "http":
        if not target.startswith(HTTP_TARGET_ALLOWLIST):
            return f"unsupported HTTP target: {target}"
        return None
    return f"unknown target_type: {target_type}"
