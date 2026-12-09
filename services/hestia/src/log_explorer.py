"""Log explorer query helpers."""

import logging

import logql
from loki_client import query_log_entries

logger = logging.getLogger(__name__)


def _escape_logql_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


async def search_logs(
    service: str | None,
    text: str | None,
    since_minutes: int,
    limit: int,
) -> dict:
    """Search cluster logs using a service and optional text filter."""
    selector = '{namespace="microservices"}'
    if service:
        app = logql._APP_LABELS.get(service, service)
        selector = f'{selector[:-1]}, app="{_escape_logql_literal(app)}"}}'

    query = selector
    if text:
        lowered = text.lower()
        if any(token in lowered for token in logql._ERROR_TOKENS):
            query = f"{selector} {logql._ERROR_FILTER}"
        else:
            query = f'{selector} |= "{_escape_logql_literal(text)}"'

    entries = await query_log_entries(query, limit, since_minutes)
    return {"entries": entries, "query": query}
