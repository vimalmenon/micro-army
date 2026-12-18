import importlib.util
import json
import logging
import re
from io import StringIO
from pathlib import Path

import pytest
from log_config import CorrelationIdFilter, JSONFormatter, setup_logging

_SECRET_VALUE_PATTERN = re.compile(
    r"(?i)(?:"
    r"bearer\s+\S+"
    r"|(?:api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd|authorization)"
    r"\s*[:=]\s*\S+"
    r"|(?:sk|pk|rk)-[a-z0-9-]{8,}"
    r"|gh[pousr]_[a-z0-9]{8,}"
    r"|xox[baprs]-[a-z0-9-]{8,}"
    r"|akia[0-9a-z]{12,}"
    r")"
)


def assert_no_secret_like_values(serialized_json: str) -> None:
    """Fail when a serialized log line carries token, API-key or secret-like values."""
    entry = json.loads(serialized_json)
    assert isinstance(entry, dict)
    assert _SECRET_VALUE_PATTERN.search(serialized_json) is None, serialized_json
    assert _SECRET_VALUE_PATTERN.search(str(entry.get("message", ""))) is None


def test_json_formatter_includes_exception_and_extra_fields() -> None:
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JSONFormatter("test-service"))
    logger = logging.getLogger("test-log-config-exception")
    original_level = logger.level
    original_propagate = logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    try:
        try:
            raise ValueError("bad value")
        except ValueError:
            logger.exception("failed", extra={"custom_field": "extra-value"})
    finally:
        logger.removeHandler(handler)
        logger.setLevel(original_level)
        logger.propagate = original_propagate

    entry = json.loads(stream.getvalue().strip())
    assert entry["message"] == "failed"
    assert entry["service"] == "test-service"
    assert entry["level"] == "ERROR"
    assert entry["exception"] == {"type": "ValueError", "message": "bad value"}
    assert entry["custom_field"] == "extra-value"


def test_setup_logging_configures_root_logger_and_quiet_libraries() -> None:
    root = logging.getLogger()
    original_handlers = root.handlers[:]
    original_level = root.level
    library_names = ("boto3", "botocore", "httpx", "urllib3")
    original_library_levels = {
        name: logging.getLogger(name).level for name in library_names
    }

    try:
        setup_logging("test-setup-service", level=logging.DEBUG)

        assert root.level == logging.DEBUG
        assert len(root.handlers) == 1
        handler = root.handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        assert isinstance(handler.formatter, JSONFormatter)
        assert any(isinstance(f, CorrelationIdFilter) for f in handler.filters)
        for name in library_names:
            assert logging.getLogger(name).level == logging.WARNING
    finally:
        for current_handler in root.handlers[:]:
            root.removeHandler(current_handler)
        for original_handler in original_handlers:
            root.addHandler(original_handler)
        root.setLevel(original_level)
        for name, level in original_library_levels.items():
            logging.getLogger(name).setLevel(level)


def test_log_config_import_error_fallback_uses_top_level_correlation() -> None:
    path = Path(__file__).resolve().parents[1] / "log_config.py"
    spec = importlib.util.spec_from_file_location("log_config_fallback_probe", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    record = logging.LogRecord(
        "fallback", logging.INFO, __file__, 1, "fallback message", None, None
    )
    entry = json.loads(module.JSONFormatter("fallback-service").format(record))
    assert entry["service"] == "fallback-service"
    assert entry["message"] == "fallback message"
    assert module.CorrelationIdFilter().filter(record) is True


def test_new_logger_info_message_serializes_as_json_with_required_keys() -> None:
    import correlation as correlation_module

    root = logging.getLogger()
    original_handlers = root.handlers[:]
    original_root_level = root.level
    library_names = ("boto3", "botocore", "httpx", "urllib3")
    original_library_levels = {
        name: logging.getLogger(name).level for name in library_names
    }

    stream = StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("test-log-config-new-info")
    original_level = logger.level
    original_propagate = logger.propagate
    token = correlation_module._correlation_id.set("corr-2653-test")

    try:
        setup_logging("orpheus")
        handler.setFormatter(JSONFormatter("orpheus"))
        handler.addFilter(CorrelationIdFilter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False

        logger.info("Applied put_item for %s", "story/S-1")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(original_level)
        logger.propagate = original_propagate
        correlation_module._correlation_id.reset(token)
        for current_handler in root.handlers[:]:
            root.removeHandler(current_handler)
        for original_handler in original_handlers:
            root.addHandler(original_handler)
        root.setLevel(original_root_level)
        for name, level in original_library_levels.items():
            logging.getLogger(name).setLevel(level)

    line = stream.getvalue().strip()
    assert len(line.splitlines()) == 1
    entry = json.loads(line)
    assert {"service", "correlation_id", "level", "message"}.issubset(entry)
    assert entry["service"] == "orpheus"
    assert entry["correlation_id"] == "corr-2653-test"
    assert entry["level"] == "INFO"
    assert entry["message"] == "Applied put_item for story/S-1"
    assert_no_secret_like_values(line)
    lowered = line.lower()
    for forbidden in ("token", "api_key", "apikey", "secret", "password", "bearer"):
        assert forbidden not in lowered


@pytest.mark.parametrize(
    "leaked_message",
    [
        "Applied put_item for story/S-1 token=ghp_1234567890abcdef",
        "Applied put_item for story/S-1 api_key=sk-live-abcdef123456",
        "Applied put_item for story/S-1 Authorization: Bearer abcdef1234567890",
        "Applied put_item for story/S-1 password=hunter2secret",
        "Applied put_item for story/S-1 secret=my-secret-value",
    ],
)
def test_secret_guard_rejects_injected_secret_like_values(leaked_message) -> None:
    entry = {
        "timestamp": "2026-12-18T00:00:00+00:00",
        "level": "INFO",
        "service": "orpheus",
        "logger": "test-log-config-new-info",
        "message": leaked_message,
        "correlation_id": "corr-2654-test",
    }

    with pytest.raises(AssertionError):
        assert_no_secret_like_values(json.dumps(entry))


def test_json_formatter_output_with_injected_secret_fails_guard() -> None:
    record = logging.LogRecord(
        "test-log-config-new-info",
        logging.INFO,
        __file__,
        1,
        "Applied put_item for %s",
        ("story/S-1 api_key=sk-live-abcdef123456",),
        None,
    )

    serialized = JSONFormatter("orpheus").format(record)

    assert "Applied put_item for story/S-1" in serialized
    with pytest.raises(AssertionError):
        assert_no_secret_like_values(serialized)
