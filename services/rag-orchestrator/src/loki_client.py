"""Loki client — query the cluster log store for log lines."""

import logging
import time

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers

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


async def query_log_entries(
    logql: str, limit: int, since_minutes: int | None = None
) -> list[dict]:
    """Run a Loki query and return structured log entries.

    Returns one dict per log line: ``{"ts": <nanos>, "line": <str>, "app": <str>}``
    in ascending time order. Uses an instant query when ``since_minutes`` is
    ``None``, else a range query over the trailing window.
    """
    now = int(time.time())
    endpoint = "query" if since_minutes is None else "query_range"
    params = {"query": logql, "limit": str(limit)}

    if since_minutes is not None:
        params.update({"start": str(now - since_minutes * 60), "end": str(now)})

    url = f"{settings.loki_svc_url.rstrip('/')}/loki/api/v1/{endpoint}"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, params=params, headers=correlation_headers())

        if resp.status_code != 200:
            logger.warning(
                "loki %s returned %s: %s", endpoint, resp.status_code, resp.text[:300]
            )
            return []

        data = resp.json()
        entries: list[dict] = []

        for result in data.get("data", {}).get("result", []):
            app = str(result.get("stream", {}).get("app", ""))
            for value in result.get("values", []):
                if not isinstance(value, list) or len(value) < 2:
                    continue
                entries.append({"ts": int(value[0]), "line": str(value[1]), "app": app})

        entries.sort(key=lambda entry: entry["ts"])
        return entries
    except Exception as exc:  # noqa: BLE001 — logs must fail soft
        logger.warning("failed to query Loki log entries: %s", exc)
        return []


async def list_app_labels() -> list[str]:
    """Return sorted application labels available in Loki."""
    url = f"{settings.loki_svc_url.rstrip('/')}/loki/api/v1/label/app/values"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=correlation_headers())

        if resp.status_code != 200:
            logger.warning(
                "loki app labels returned %s: %s", resp.status_code, resp.text[:300]
            )
            return []

        data = resp.json().get("data", [])
        if not isinstance(data, list):
            return []
        return sorted(str(label) for label in data)
    except Exception as exc:  # noqa: BLE001 — logs must fail soft
        logger.warning("failed to list Loki app labels: %s", exc)
        return []
