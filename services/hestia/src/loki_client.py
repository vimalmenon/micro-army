"""Loki client — query the cluster log store for log lines."""

import logging

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)


async def query_logs(logql: str, limit: int) -> list[str]:
    """Run an instant LogQL query and return the flattened log line strings.

    Returns one string per log entry (the message from each ``values`` row),
    preserving Loki's time-ascending order.
    """
    url = f"{settings.loki_svc_url.rstrip('/')}/loki/api/v1/query"
    params = {"query": logql, "limit": str(limit)}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params=params, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("loki query returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"loki query returned {resp.status_code}")

    data = resp.json()
    lines: list[str] = []
    for result in data.get("data", {}).get("result", []):
        for value in result.get("values", []):
            # values rows are [<ts_nanoseconds>, <log line>]
            if isinstance(value, list) and len(value) >= 2:
                lines.append(str(value[1]))
    return lines
