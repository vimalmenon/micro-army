from croniter import CroniterBadCronError, croniter

TIMEZONE_ALLOWLIST: frozenset[str] = frozenset({"Asia/Hong_Kong", "UTC"})
SERVICE_COMMAND_ALLOWLIST: frozenset[str] = frozenset(
    {
        "classify_story_features",
        "sync_oracle_po_report",
        "scope_drift_report",
        "backlog_cleanup_report",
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
        croniter(expr)
    except CroniterBadCronError as exc:
        return f"invalid cron expression: {exc}"
    return None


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
