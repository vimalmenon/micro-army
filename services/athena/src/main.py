"""wiki-svc — Tag-based wiki knowledge store over DynamoDB + S3.

Articles are stored in DynamoDB (via dynamo-svc) with `app="wiki"`.
File attachments go to S3 (via s3-svc). Tags enable flexible categorisation
for homelab configs, video scripts, blog posts, AI memory, and more.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import logging
import os
import re
from collections.abc import Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from shared.correlation import correlation_headers
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.openapi.utils import get_openapi
from fastapi.responses import Response

from auth.dependencies import require_user
from auth.openapi import (
    get_swagger_ui_init_oauth,
    inject_browse_security,
    inject_security_scheme,
)
from config import settings
from models import (
    ArticleListResponse,
    ArticleResponse,
    CreateArticleRequest,
    DeleteResponse,
    FileAttachRequest,
    FileAttachResponse,
    HealthResponse,
    PublishRequest,
    PublishResponse,
    UpdateArticleRequest,
    _now,
)
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler
from shared.correlation import CorrelationIdMiddleware

setup_logging("athena")
logger = logging.getLogger(__name__)

# All wiki articles live under this DynamoDB partition
APP_PARTITION = "wiki"


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting athena...")
    yield
    logger.info("Shutting down athena...")


app = FastAPI(
    title="athena",
    description="Tag-based wiki knowledge store — DynamoDB-backed, S3 file attachments",
    version="1.0.0",
    lifespan=lifespan,
    swagger_ui_init_oauth=get_swagger_ui_init_oauth(),
)


def custom_openapi() -> dict[str, Any]:
    """Inject the Cognito OAuth2 scheme so Swagger UI shows an Authorize button."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    schema = inject_security_scheme(schema)
    schema = inject_browse_security(schema)
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi

# ─── Prometheus metrics ─────────────────────────
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


# ═══════════════════════════════════════════════
# Internal helpers
# ═══════════════════════════════════════════════

DYNAMO_API = ""


def _dynamo_url(path: str) -> str:
    return f"{settings.dynamo_svc_url.rstrip('/')}{path}"


async def _call_dynamo(method: str, path: str, json_body: dict | None = None) -> Any:
    """Call dynamo-svc and return parsed JSON response. Raises on non-200."""
    url = _dynamo_url(path)
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.request(
            method, url, json=json_body, headers=correlation_headers()
        )

    if resp.status_code != 200:
        logger.error(
            "dynamo-svc %s %s → %s: %s", method, path, resp.status_code, resp.text[:300]
        )
        raise HTTPException(
            status_code=502,
            detail=f"Upstream error: dynamo-svc returned {resp.status_code}",
        )

    try:
        return resp.json()
    except Exception:
        logger.error("dynamo-svc returned non-JSON: %s", resp.text[:300])
        raise HTTPException(status_code=502, detail="Invalid response from dynamo-svc")


async def _call_s3(method: str, path: str, **params) -> httpx.Response | None:
    """Call s3-svc. Returns None for 404s (not found), raises for errors."""
    url = f"{settings.s3_svc_url.rstrip('/')}{path}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.request(
            method, url, params=params, headers=correlation_headers()
        )

    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.error(
            "s3-svc %s %s → %s: %s", method, path, resp.status_code, resp.text[:300]
        )
        raise HTTPException(
            status_code=502,
            detail=f"Upstream error: s3-svc returned {resp.status_code}",
        )
    return resp


async def _fetch_all_items(app: str = APP_PARTITION) -> list[dict[str, Any]]:
    """Scan dynamo-svc for all items in a given app partition."""
    body = {
        "filter_expression": "app = :app",
        "expression_attr_values": {":app": app},
    }
    data = await _call_dynamo("POST", "/vimal/scan", json_body=body)
    if isinstance(data, dict):
        return data.get("items", [])
    return []


async def _fetch_item(app: str, item_id: str) -> dict[str, Any] | None:
    """Fetch a single item. Returns None if not found."""
    try:
        data = await _call_dynamo("GET", f"/vimal/item/{app}?id={item_id}")
        if isinstance(data, dict) and "item" in data:
            return data["item"]
        return None
    except HTTPException:
        return None


async def _put_item(item: dict[str, Any]) -> dict:
    """Create or update an item in DynamoDB via dynamo-svc."""
    return await _call_dynamo("POST", "/vimal/item", json_body=item)


async def persist_knowledge_entry(payload: PublishRequest) -> PublishResponse:
    """Persist a published knowledge entry in the wiki partition."""
    now = _now()
    metadata = payload.metadata or {}
    entry_id = str(
        metadata.get("id")
        or metadata.get("slug")
        or hashlib.sha256(payload.body.encode("utf-8")).hexdigest()[:16]
    )
    stripped_body = payload.body.strip()
    title = str(
        metadata.get("title")
        or (stripped_body.splitlines()[0][:80] if stripped_body else entry_id)
    )
    item = {
        "app": APP_PARTITION,
        "id": entry_id,
        "title": title,
        "content": payload.body,
        "body": payload.body,
        "tags": payload.tags,
        "metadata": metadata,
        "files": [],
        "author": str(metadata.get("author") or "athena"),
        "created_at": now,
        "updated_at": now,
    }
    await _put_item(item)
    logger.info("Knowledge entry published: id=%s", entry_id)
    return PublishResponse(id=entry_id, created_at=now, updated_at=now)


persist_publish = persist_knowledge_entry
persist_entry = persist_knowledge_entry


async def put_item(
    item: dict[str, Any], *, apply: bool = False
) -> dict[str, Any] | None:
    """Write a backfill item only when explicitly applying changes."""
    if not apply:
        logger.info("dry-run: skipping put_item for id=%s", item.get("id"))
        return None
    result = await _put_item(item)
    logger.info("put_item succeeded: app=%s id=%s", item.get("app"), item.get("id"))
    return result


async def run_backfill(
    items: list[dict[str, Any]] | None = None, *, apply: bool = False
) -> dict[str, int]:
    """Count eligible backfill records and write them only in apply mode."""
    records = (
        list(items) if items is not None else await _fetch_all_items(APP_PARTITION)
    )
    eligible = [record for record in records if isinstance(record, dict)]
    written = 0
    if apply:
        for record in eligible:
            await put_item(record, apply=True)
            written += 1
    return {"total": len(records), "eligible": len(eligible), "written": written}


async def _delete_item(app: str, item_id: str) -> bool:
    """Delete an item from DynamoDB. Returns True if deleted."""
    try:
        await _call_dynamo("DELETE", f"/vimal/item/{app}?id={item_id}")
        return True
    except HTTPException:
        return False


def _sanitise_filename(name: str) -> str:
    """Strip path traversal and dangerous characters from a filename."""
    # Remove anything that isn't alphanumeric, dot, hyphen, underscore
    safe = re.sub(r"[^a-zA-Z0-9._-]", "_", name)
    # Prevent path traversal
    safe = safe.replace("..", "_")
    # Limit length
    return safe[:255]


def _validate_file(name: str, data_b64: str) -> tuple[str, bytes]:
    """Validate filename extension and size. Returns (safe_name, decoded_bytes)."""
    # Check extension
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in settings.allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"File type '.{ext}' not allowed. Allowed: {', '.join(settings.allowed_extensions)}",
        )

    # Sanitise name
    safe_name = _sanitise_filename(name)

    # Decode and check size
    try:
        raw = base64.b64decode(data_b64)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid base64 data")

    if len(raw) > settings.max_file_size:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({len(raw)} bytes). Max: {settings.max_file_size} bytes",
        )

    return safe_name, raw


# ═══════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════

# ─── Health ─────────────────────────────────────


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


# ─── List articles ───────────────────────────────


@app.get("/wiki", response_model=ArticleListResponse, tags=["wiki"])
async def list_articles(
    tag: list[str] = Query(default=[], description="Filter by tag(s) — AND logic"),
    author: str | None = Query(None, description="Filter by author"),
):
    """List all wiki articles, optionally filtered by tag(s) and/or author."""
    items = await _fetch_all_items()
    articles = [ArticleResponse.from_dynamo(i) for i in items]

    # Filter by tags (AND — all specified tags must be present)
    if tag:
        tag_set = set(tag)
        articles = [a for a in articles if tag_set.issubset(set(a.tags))]

    # Filter by author
    if author:
        articles = [a for a in articles if a.author == author]

    return ArticleListResponse(articles=articles, count=len(articles))


# ─── Browse knowledge entries (read-only) ────────


def _knowledge_entry(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "app": item.get("app", APP_PARTITION),
        "id": item.get("id", ""),
        "title": item.get("title", ""),
        "body": item.get("body") or item.get("content", ""),
        "tags": item.get("tags", []),
        "metadata": item.get("metadata", {}),
        "author": item.get("author", "unknown"),
        "created_at": item.get("created_at", ""),
        "updated_at": item.get("updated_at", ""),
    }


async def fetch_knowledge_body(entry: dict[str, Any]) -> str:
    """Fetch an entry body from Atlas S3, failing soft to local content."""
    fallback = str(entry.get("body") or entry.get("content") or "")
    metadata = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    key = entry.get("s3_key") or entry.get("body_s3_key") or metadata.get("s3_key")
    if not key:
        return fallback
    try:
        resp = await _call_s3(
            "GET", "/bytes", name=str(entry.get("id") or "entry"), key=str(key)
        )
        if resp is None or not resp.content:
            return fallback
        return resp.content.decode("utf-8", errors="replace") or fallback
    except Exception as exc:
        logger.error(
            "Failed to fetch knowledge body for %s from S3: %s",
            entry.get("id"),
            exc,
        )
        return fallback


@app.get("/wiki/knowledge", tags=["knowledge"])
async def browse_knowledge() -> dict[str, Any]:
    """Read-only browse of tag-based wiki knowledge entries."""
    items = await _fetch_all_items(APP_PARTITION)
    entries = [_knowledge_entry(item) for item in items if isinstance(item, dict)]
    logger.info("Knowledge entries browsed: count=%d", len(entries))
    return {"items": entries}


@app.get("/wiki/knowledge/{entry_id}", tags=["knowledge"])
async def get_knowledge_entry(entry_id: str) -> dict[str, Any]:
    """Read-only fetch of a single knowledge entry by id."""
    item = await _fetch_item(APP_PARTITION, entry_id)
    if item is None:
        raise HTTPException(
            status_code=404, detail=f"Knowledge entry '{entry_id}' not found"
        )
    entry = _knowledge_entry(item)
    entry["body"] = await fetch_knowledge_body(item)
    logger.info("Knowledge entry read: id=%s", entry_id)
    return entry


# ─── Get single article ──────────────────────────


@app.get("/wiki/{article_id}", response_model=ArticleResponse, tags=["wiki"])
async def get_article(article_id: str):
    """Get a single wiki article by its slug."""
    item = await _fetch_item(APP_PARTITION, article_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Article '{article_id}' not found")
    return ArticleResponse.from_dynamo(item)


# ─── Search articles ─────────────────────────────


@app.get("/wiki/search/{query}", response_model=ArticleListResponse, tags=["wiki"])
async def search_articles(query: str):
    """Search article titles and content for a query string."""
    items = await _fetch_all_items()
    q = query.lower()
    matches = [
        ArticleResponse.from_dynamo(i)
        for i in items
        if q in i.get("title", "").lower()
        or q in i.get("content", "").lower()
        or any(q in t.lower() for t in i.get("tags", []))
    ]
    return ArticleListResponse(articles=matches, count=len(matches))


# ─── Create article ──────────────────────────────


@app.post(
    "/wiki",
    response_model=ArticleResponse,
    status_code=201,
    tags=["wiki"],
    dependencies=[Depends(require_user)],
)
async def create_article(
    body: CreateArticleRequest,
    author: str = Query("elara", description="Article author"),
):
    """Create a new wiki article."""
    now = _now()
    item = {
        "app": APP_PARTITION,
        "id": body.id,
        "title": body.title.strip(),
        "content": body.content.strip(),
        "tags": body.tags,
        "files": [],
        "author": author,
        "created_at": now,
        "updated_at": now,
    }

    try:
        await _put_item(item)
    except HTTPException:
        raise  # re-raise 502 from upstream

    logger.info(
        "Article created: id=%s title=%s tags=%s",
        item["id"],
        item["title"],
        item["tags"],
    )
    return ArticleResponse.from_dynamo(item)


@app.post(
    "/wiki/publish",
    response_model=PublishResponse,
    status_code=201,
    tags=["wiki"],
    dependencies=[Depends(require_user)],
)
@app.post(
    "/publish",
    response_model=PublishResponse,
    status_code=201,
    tags=["wiki"],
    dependencies=[Depends(require_user)],
)
async def publish_knowledge(body: PublishRequest) -> PublishResponse:
    """Publish a knowledge entry to the Athena wiki."""
    return await persist_knowledge_entry(body)


# ─── Update article ──────────────────────────────


@app.put(
    "/wiki/{article_id}",
    response_model=ArticleResponse,
    tags=["wiki"],
    dependencies=[Depends(require_user)],
)
async def update_article(article_id: str, body: UpdateArticleRequest):
    """Update an existing wiki article. Only provided fields are changed."""
    existing = await _fetch_item(APP_PARTITION, article_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Article '{article_id}' not found")

    now = _now()
    if body.title is not None:
        existing["title"] = body.title.strip()
    if body.content is not None:
        existing["content"] = body.content.strip()
    if body.tags is not None:
        existing["tags"] = body.tags
    existing["updated_at"] = now

    await _put_item(existing)
    logger.info("Article updated: id=%s", article_id)
    return ArticleResponse.from_dynamo(existing)


# ─── Delete article ──────────────────────────────


@app.delete(
    "/wiki/{article_id}",
    response_model=DeleteResponse,
    tags=["wiki"],
    dependencies=[Depends(require_user)],
)
async def delete_article(article_id: str):
    """Delete a wiki article and its file attachments."""
    # Fetch the article first to clean up files
    existing = await _fetch_item(APP_PARTITION, article_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Article '{article_id}' not found")

    # Delete any attached files from S3
    for f in existing.get("files", []):
        try:
            await _call_s3(
                "DELETE", "/delete", name=f.get("name", ""), key=f.get("key", "")
            )
        except HTTPException:
            logger.warning("Failed to delete S3 file: %s", f.get("key", "unknown"))

    # Delete the DynamoDB item
    deleted = await _delete_item(APP_PARTITION, article_id)
    if not deleted:
        raise HTTPException(
            status_code=500, detail="Failed to delete article from database"
        )

    logger.info(
        "Article deleted: id=%s files_cleaned=%d",
        article_id,
        len(existing.get("files", [])),
    )
    return DeleteResponse(deleted=True, id=article_id)


# ─── Attach file ─────────────────────────────────


@app.post(
    "/wiki/{article_id}/files",
    response_model=FileAttachResponse,
    status_code=201,
    tags=["files"],
    dependencies=[Depends(require_user)],
)
async def attach_file(article_id: str, body: FileAttachRequest):
    """Upload a file attachment to an existing wiki article."""
    # Verify article exists
    existing = await _fetch_item(APP_PARTITION, article_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Article '{article_id}' not found")

    # Validate file
    safe_name, raw_data = _validate_file(body.name, body.data)

    # Upload to S3 via s3-svc — organise under images/wiki/{article_id}/
    s3_key = f"images/wiki/{article_id}"
    import base64 as b64

    data_b64 = b64.b64encode(raw_data).decode()

    # Call s3-svc upload
    url = f"{settings.s3_svc_url.rstrip('/')}/upload"
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            url,
            json={"name": safe_name, "data": data_b64, "key": s3_key},
            headers=correlation_headers(),
        )

    if resp.status_code != 200:
        logger.error("s3-svc upload failed: %s: %s", resp.status_code, resp.text[:300])
        raise HTTPException(status_code=502, detail="File upload to S3 failed")

    full_s3_key = resp.json().get("s3_key", f"{s3_key}/{safe_name}")

    # Update the article's files list in DynamoDB
    file_entry = {"name": safe_name, "key": full_s3_key, "size": len(raw_data)}
    files = existing.get("files", [])
    files.append(file_entry)
    existing["files"] = files
    existing["updated_at"] = _now()
    await _put_item(existing)

    logger.info(
        "File attached: article=%s file=%s size=%d",
        article_id,
        safe_name,
        len(raw_data),
    )
    return FileAttachResponse(
        success=True, s3_key=full_s3_key, name=safe_name, size=len(raw_data)
    )


# ─── Download file ───────────────────────────────


@app.get("/wiki/{article_id}/files/{file_name}", tags=["files"])
async def download_file(article_id: str, file_name: str):
    """Download a file attached to a wiki article."""
    # Verify article exists
    existing = await _fetch_item(APP_PARTITION, article_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Article '{article_id}' not found")

    # Find the file in the article's files list
    file_entry = next(
        (f for f in existing.get("files", []) if f.get("name") == file_name), None
    )
    if file_entry is None:
        raise HTTPException(
            status_code=404,
            detail=f"File '{file_name}' not found on article '{article_id}'",
        )

    # Fetch from s3-svc
    resp = await _call_s3(
        "GET", "/bytes", name=file_name, key=f"images/wiki/{article_id}"
    )
    if resp is None:
        raise HTTPException(status_code=404, detail="File not found in S3")

    content_type = file_entry.get("content_type", "application/octet-stream")
    return Response(content=resp.content, media_type=content_type)


# ─── List files for article ──────────────────────


@app.get("/wiki/{article_id}/files", tags=["files"])
async def list_files(article_id: str):
    """List all file attachments for a wiki article."""
    existing = await _fetch_item(APP_PARTITION, article_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Article '{article_id}' not found")

    return {"files": existing.get("files", []), "count": len(existing.get("files", []))}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Athena backfill.")
    parser.add_argument(
        "--apply", action="store_true", default=False, help="Write eligible records."
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the backfill CLI and print its counts."""
    args = build_parser().parse_args(argv)
    counts = asyncio.run(run_backfill(apply=args.apply))
    print(f'Total stories: {counts["total"]}')
    print(f'Eligible stories: {counts["eligible"]}')
    print(f'Writes: {counts["written"]}')
    if not args.apply:
        print("DRY RUN — no changes written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
