from cron_validation import validate_cron_expr, validate_target, validate_timezone


def test_validate_cron_expr() -> None:
    """Cron expressions are validated for field count and syntax."""
    assert validate_cron_expr("0 */12 * * *") is None
    assert validate_cron_expr("0 * * * * *")
    assert validate_cron_expr("0 25 * * *")
    assert validate_cron_expr("not a cron")
    assert validate_cron_expr("60 * * * *")


def test_validate_timezone() -> None:
    """Only supported timezone names are accepted."""
    assert validate_timezone("Asia/Hong_Kong") is None
    assert validate_timezone("UTC") is None
    assert validate_timezone("America/New_York")
    assert validate_timezone("")


def test_validate_target() -> None:
    """Targets are validated against their target-type allowlists."""
    assert validate_target("service_command", "classify_story_features") is None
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
