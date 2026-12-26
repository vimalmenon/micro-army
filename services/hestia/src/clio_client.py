"""Clio client — write wiki articles for the AI Product Owner."""

import logging
from datetime import datetime, timezone

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


class ClioConflictError(UpstreamError):
    """Clio rejected a conditional update."""


async def put_wiki_article(
    article_id: str,
    title: str,
    content: str,
    tags: list[str] | None = None,
    *,
    author: str = "elara",
) -> dict:
    """Upsert a wiki article into Clio (app='wiki'), returning the saved item.

    Clio's DynamoDB put is an upsert, so writing the same ``app``+``id``
    overwrites the existing article (e.g. repeatedly updating ``product/roadmap``).
    """
    now = datetime.now(timezone.utc).isoformat()
    item = {
        "app": "wiki",
        "id": article_id,
        "title": title,
        "content": content,
        "tags": tags or [],
        "files": [],
        "author": author,
        "created_at": now,
        "updated_at": now,
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error(
            "clio put article returned %s: %s", resp.status_code, resp.text[:300]
        )
        raise UpstreamError(f"clio put article returned {resp.status_code}")

    data = resp.json()
    return data.get("item", item)


async def update_wiki_article(
    article_id: str,
    title: str | None = None,
    content: str | None = None,
    tags: list[str] | None = None,
) -> dict:
    """Partially update an existing wiki article in Clio."""
    existing = await get_item("wiki", article_id)
    if existing is None:
        raise UpstreamError(f"wiki article {article_id} not found")

    if title is not None:
        existing["title"] = title.strip()
    if content is not None:
        existing["content"] = content.strip()
    if tags is not None:
        existing["tags"] = tags
    existing["updated_at"] = datetime.now(timezone.utc).isoformat()

    return await put_item(
        "wiki",
        article_id,
        **{key: value for key, value in existing.items() if key not in ("app", "id")},
    )


async def get_item(app: str, id_: str) -> dict | None:
    """Read a Clio KV item by app+id; returns None on 404 or error."""
    try:
        return await get_item_strict(app, id_)
    except UpstreamError as exc:
        logger.warning("%s", exc)
        return None


def _read_item_response(resp: httpx.Response, action: str) -> dict:
    try:
        data = resp.json()
    except ValueError as exc:
        raise UpstreamError(f"clio {action} item failed: invalid JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("item"), dict):
        raise UpstreamError(f"clio {action} item failed: missing or invalid item")
    return data["item"]


async def get_item_strict(app: str, id_: str) -> dict | None:
    """Read a Clio KV item, treating only 404 as absent."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{app}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url, params={"id": id_}, headers=correlation_headers()
            )
    except httpx.HTTPError as exc:
        raise UpstreamError(f"clio get item failed: {exc}") from exc
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise UpstreamError(f"clio get item failed: HTTP {resp.status_code}")
    return _read_item_response(resp, "get")


async def update_item_fields(
    app: str,
    id_: str,
    fields: dict,
    *,
    remove_fields: list[str] | None = None,
    condition_expression: str | None = None,
    condition_attr_names: dict | None = None,
    condition_attr_values: dict | None = None,
) -> dict:
    """Atomically set or remove fields, optionally guarded by a condition."""
    names = {**(condition_attr_names or {})}
    values = {**(condition_attr_values or {})}
    sets = []
    removes = []
    for i, (field, value) in enumerate(fields.items()):
        name, placeholder = f"#f{i}", f":v{i}"
        names[name] = field
        values[placeholder] = value
        sets.append(f"{name} = {placeholder}")
    for i, field in enumerate(remove_fields or []):
        name = f"#r{i}"
        names[name] = field
        removes.append(name)
    clauses = []
    if sets:
        clauses.append("SET " + ", ".join(sets))
    if removes:
        clauses.append("REMOVE " + ", ".join(removes))
    if not clauses:
        raise UpstreamError("clio update item failed: no fields to update")
    payload = {
        "key": {"app": app, "id": id_},
        "update_expression": " ".join(clauses),
        "expression_attr_names": names,
        "expression_attr_values": values,
    }
    if condition_expression is not None:
        payload["condition_expression"] = condition_expression
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.put(url, json=payload, headers=correlation_headers())
    except httpx.HTTPError as exc:
        raise UpstreamError(f"clio update item failed: {exc}") from exc
    if resp.status_code == 409:
        raise ClioConflictError("clio update item conflict: HTTP 409")
    if resp.status_code != 200:
        raise UpstreamError(f"clio update item failed: HTTP {resp.status_code}")
    return _read_item_response(resp, "update")


async def put_item(app: str, id_: str, **fields) -> dict:
    """Upsert a Clio KV item by app+id."""
    item = {"app": app, "id": id_, **fields}
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.warning("clio put item returned %s", resp.status_code)
        raise UpstreamError(f"clio put item returned {resp.status_code}")
    return resp.json().get("item", item)


async def query_items(
    app: str,
    id_prefix: str | None = None,
    *,
    strict: bool = False,
    timeout: float = 10.0,
) -> list[dict]:
    """Query Clio KV items by app and optional id prefix (default timeout: 10.0s).

    Pass a longer timeout for large apps such as code-analysis (~5.9k items,
    ~18.7s) so a slow query doesn't fall back to returning [].
    """
    expression_attr_values = {":app": app}
    key_condition_expression = "app = :app"
    if id_prefix:
        key_condition_expression = "app = :app AND begins_with(id, :prefix)"
        expression_attr_values[":prefix"] = id_prefix
    payload = {
        "key_condition_expression": key_condition_expression,
        "expression_attr_values": expression_attr_values,
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/query"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload, headers=correlation_headers())
    except httpx.HTTPError as exc:
        if strict:
            raise UpstreamError(f"clio query items failed: {exc}") from exc
        logger.warning("clio query items failed: %s", exc)
        return []
    if resp.status_code != 200:
        if strict:
            raise UpstreamError(f"clio query items returned {resp.status_code}")
        logger.warning("clio query items returned %s", resp.status_code)
        return []
    if strict:
        try:
            items = resp.json()["items"]
            if not isinstance(items, list) or not all(
                isinstance(item, dict) for item in items
            ):
                raise ValueError("items is not a list of objects")
        except (ValueError, KeyError, TypeError) as exc:
            raise UpstreamError(
                "clio query items returned an invalid response"
            ) from exc
        return items
    return resp.json().get("items", [])
