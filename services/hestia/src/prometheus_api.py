"""Prometheus client — query the cluster metrics store."""

import logging
import time

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

_LOOKBACK_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_lookback(lookback: str) -> int:
    """Parse a duration string like '24h' / '7d' / '1h' into seconds."""
    lookback = lookback.strip()
    if lookback and lookback[-1] in _LOOKBACK_UNITS:
        try:
            return int(lookback[:-1]) * _LOOKBACK_UNITS[lookback[-1]]
        except ValueError:
            pass
    return 86400  # default 24h


async def query(promql: str) -> list[dict]:
    """Run an instant PromQL query; return data.result ([{metric, value}])."""
    url = f"{settings.prometheus_svc_url.rstrip('/')}/api/v1/query"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params={"query": promql}, headers=correlation_headers())
    if resp.status_code != 200:
        logger.error("prometheus query returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"prometheus query returned {resp.status_code}")
    data = resp.json()
    if data.get("status") != "success":
        raise UpstreamError(f"prometheus query not successful: {data.get('error', '')}")
    return data.get("data", {}).get("result", [])


async def query_range(promql: str, lookback: str = "24h", step: str = "5m") -> list[dict]:
    """Run a range query over the lookback window; return data.result ([{metric, values}])."""
    end = int(time.time())
    start = end - parse_lookback(lookback)
    url = f"{settings.prometheus_svc_url.rstrip('/')}/api/v1/query_range"
    params = {"query": promql, "start": str(start), "end": str(end), "step": step}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, params=params, headers=correlation_headers())
    if resp.status_code != 200:
        logger.error("prometheus query_range returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"prometheus query_range returned {resp.status_code}")
    data = resp.json()
    if data.get("status") != "success":
        raise UpstreamError(f"prometheus query_range not successful: {data.get('error', '')}")
    return data.get("data", {}).get("result", [])
