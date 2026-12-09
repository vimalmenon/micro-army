"""Structured JSON logging for micro-army services."""

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

try:
    from .correlation import get_correlation_id
except ImportError:  # pragma: no cover - bare import when tests run from shared/
    from correlation import get_correlation_id


class CorrelationIdFilter(logging.Filter):
    """Attach the current correlation ID to log records when present."""

    def filter(self, record: logging.LogRecord) -> bool:
        correlation_id = get_correlation_id()
        if correlation_id:
            record.correlation_id = correlation_id
        return True


class JSONFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def __init__(self, service_name: str) -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        fields: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "message": record.getMessage(),
        }

        correlation_id = getattr(record, "correlation_id", None) or get_correlation_id()
        if correlation_id:
            fields["correlation_id"] = correlation_id

        if record.exc_info and record.exc_info[0]:
            fields["exception"] = {
                "type": record.exc_info[0].__name__,
                "message": str(record.exc_info[1]),
            }

        excluded = {
            "args",
            "asctime",
            "created",
            "correlation_id",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "message",
            "module",
            "msecs",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "service_name",
        }
        for key, value in record.__dict__.items():
            if key not in excluded:
                fields[key] = value

        return json.dumps(fields, default=str)


def setup_logging(service_name: str, level: int = logging.INFO) -> None:
    """Configure the root logger with JSON output to stdout."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter(service_name))
    handler.addFilter(CorrelationIdFilter())

    root = logging.getLogger()
    for existing_handler in root.handlers[:]:
        root.removeHandler(existing_handler)
    root.addHandler(handler)
    root.setLevel(level)

    logging.getLogger("boto3").setLevel(logging.WARNING)
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
