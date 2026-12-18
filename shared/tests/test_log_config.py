import importlib.util
import json
import logging
from io import StringIO
from pathlib import Path

from log_config import CorrelationIdFilter, JSONFormatter, setup_logging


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
