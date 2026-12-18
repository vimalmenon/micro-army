"""Aggregated OpenAPI schema for Hestia — merges configured upstream schemas.

Hestia's own schema is always returned; each registered upstream FastAPI
service is fetched from ``{base_url}/openapi.json`` fail-soft (unreachable or
malformed upstreams are skipped and recorded under ``x-upstreams``).
"""

from __future__ import annotations

import copy
import logging
from typing import Any

import httpx
from shared.correlation import correlation_headers

from config import settings

logger = logging.getLogger(__name__)

OPENAPI_FETCH_TIMEOUT = 3.0
AGGREGATED_MARKER = "x-aggregated"

# Upstream FastAPI services whose /openapi.json is merged into Hestia's schema.
UPSTREAM_SETTINGS: tuple[tuple[str, str], ...] = (
    ("athena", "athena_svc_url"),
    ("clio", "clio_svc_url"),
    ("pythia", "pythia_svc_url"),
)


def default_upstreams() -> list[tuple[str, str]]:
    """Return (name, base_url) pairs for every configured upstream service."""
    upstreams: list[tuple[str, str]] = []
    for name, attr in UPSTREAM_SETTINGS:
        url = str(getattr(settings, attr, "") or "").strip().rstrip("/")
        if url:
            upstreams.append((name, url))
    return upstreams


def _prefix_refs(value: Any, prefix: str) -> Any:
    """Rewrite component $refs in a copied upstream fragment to our prefixed names."""
    if isinstance(value, dict):
        return {key: _prefix_refs(item, prefix) for key, item in value.items()}
    if isinstance(value, list):
        return [_prefix_refs(item, prefix) for item in value]
    if isinstance(value, str):
        if value.startswith("#/components/schemas/"):
            return f"#/components/schemas/{prefix}{value.rsplit('/', 1)[-1]}"
        if value.startswith("#/components/securitySchemes/"):
            return f"#/components/securitySchemes/{prefix}{value.rsplit('/', 1)[-1]}"
    return value


def merge_upstream_schema(
    base_schema: dict[str, Any], name: str, upstream: dict[str, Any]
) -> dict[str, Any]:
    """Merge one upstream schema into base_schema in place and return it."""
    prefix = f"{name}__"
    base_paths = base_schema.setdefault("paths", {})
    for path, operations in (upstream.get("paths") or {}).items():
        normalized = path if path.startswith("/") else f"/{path}"
        base_paths[f"/{name}{normalized}"] = _prefix_refs(
            copy.deepcopy(operations), prefix
        )

    base_components = base_schema.setdefault("components", {})
    upstream_components = upstream.get("components") or {}
    for section, entries in upstream_components.items():
        if not isinstance(entries, dict):
            continue
        target = base_components.setdefault(section, {})
        for key, definition in entries.items():
            target[f"{prefix}{key}"] = _prefix_refs(copy.deepcopy(definition), prefix)
    return base_schema


def _make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=OPENAPI_FETCH_TIMEOUT)


async def fetch_upstream_schema(
    client: httpx.AsyncClient, name: str, base_url: str
) -> dict[str, Any] | None:
    """Fetch one upstream's /openapi.json; return None if fetching or decoding fails."""
    url = f"{base_url.rstrip('/')}/openapi.json"
    try:
        resp = await client.get(url, headers=correlation_headers())
        resp.raise_for_status()
        schema = resp.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        logger.warning("openapi aggregation skipped %s (%s): %s", name, url, exc)
        return None
    if (
        not isinstance(schema, dict)
        or not isinstance(schema.get("paths"), dict)
        or not isinstance(schema.get("components", {}), dict)
    ):
        logger.warning("openapi aggregation skipped %s (%s): invalid schema", name, url)
        return None
    return schema


async def build_aggregated_openapi(
    base_schema: dict[str, Any],
    *,
    upstreams: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Return a copy of base_schema with upstream schemas merged fail-soft."""
    schema = copy.deepcopy(base_schema)
    schema[AGGREGATED_MARKER] = True
    merged: dict[str, Any] = {}
    targets = default_upstreams() if upstreams is None else upstreams
    if targets:
        async with _make_client() as client:
            for name, base_url in targets:
                upstream = await fetch_upstream_schema(client, name, base_url)
                if upstream is None:
                    merged[name] = {"url": base_url, "status": "skipped"}
                    continue
                merge_upstream_schema(schema, name, upstream)
                merged[name] = {"url": base_url, "status": "merged"}
    schema["x-upstreams"] = merged
    return schema
