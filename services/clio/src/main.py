import argparse
import asyncio
import inspect
import logging
from collections.abc import Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from botocore.exceptions import ClientError
from fastapi import FastAPI, HTTPException, Path
from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

from config import settings
from dynamo_client import DynamoClient
from models import (
    DeleteResponse,
    HealthResponse,
    ItemListResponse,
    ItemResponse,
    QueryRequest,
    ScanRequest,
    UpdateRequest,
)

setup_logging("clio")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting clio...")
    DynamoClient()
    yield
    logger.info("Shutting down clio...")


app = FastAPI(
    title="clio",
    description="Amazon DynamoDB gateway microservice",
    version="1.0.0",
    lifespan=lifespan,
)

# ─── Prometheus metrics ─────────────────────────
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)

dynamo = DynamoClient()


def _build_key(app: str, id: str | None = None) -> dict:
    key: dict = {"app": app}
    if id:
        key["id"] = id
    return key


STORY_PARTITION = "story"


async def propagate_parent_started_at(
    story: dict[str, Any],
    parent: dict[str, Any] | None = None,
) -> bool:
    """Propagate a child's ``started_at`` to a parent where it is NULL or absent.

    Uses a direct DynamoDB update and leaves a supplied or fetched parent's
    non-NULL timestamp unchanged. Errors are logged and never raised.

    Args:
        story: Child story containing the timestamp and optional parent reference.
        parent: Parent record to update, or None to look it up in DynamoDB.

    Returns:
        True if the timestamp was written; False if skipped or on error.
    """
    story_id = parent_id = None
    try:
        if not isinstance(story, dict):
            return False
        started_at = story.get("started_at")
        if not isinstance(started_at, str) or not started_at.strip():
            return False
        story_id = str(story.get("id") or story.get("identifier") or "")

        if parent is None:
            parent_ref = story.get("parent_id") or story.get("parent")
            if not isinstance(parent_ref, str) or not parent_ref.strip():
                return False
            parent_id = parent_ref.strip()
            parent = dynamo.get_item(
                settings.dynamo_table_name, {"app": STORY_PARTITION, "id": parent_id}
            )
            if inspect.isawaitable(parent):
                parent = await parent

        if not isinstance(parent, dict) or parent.get("started_at") is not None:
            return False
        parent_id = str(parent.get("id") or parent.get("identifier") or "").strip()
        if not parent_id:
            return False
        key = {"app": str(parent.get("app") or STORY_PARTITION), "id": parent_id}
        result = dynamo.update_item(
            settings.dynamo_table_name,
            key=key,
            update_expression="SET started_at = :started_at",
            expression_attr_values={":started_at": started_at},
        )
        if inspect.isawaitable(result):
            await result

        parent["started_at"] = started_at
        logger.info(
            "Propagated started_at for parent %s from story %s", parent_id, story_id
        )
        return True
    except Exception as exc:
        logger.error(
            "Failed to propagate parent started_at for story %s (parent %s): %s",
            story_id,
            parent_id,
            exc,
        )
        return False


def build_unparented_stories_backfill(
    stories: list[dict] | None = None,
) -> list[dict]:
    """Return story records that have no parent (missing or empty ``parent``).

    Queries the story partition through the DynamoDB gateway when ``stories``
    is omitted. Records whose ``parent`` field is missing, ``None`` or a blank
    string are included; records with a non-empty parent are excluded.
    """
    items = (
        stories
        if stories is not None
        else dynamo.query(
            settings.dynamo_table_name,
            key_condition_expression="app = :app",
            expression_attr_values={":app": STORY_PARTITION},
        )
    )
    unparented: list[dict] = []
    for story in items or []:
        if not isinstance(story, dict):
            continue
        parent = story.get("parent")
        if parent is None or (isinstance(parent, str) and not parent.strip()):
            unparented.append(story)
    return unparented


def build_backfill_updates(
    stories: list[dict] | None = None,
) -> list[dict]:
    """Return story records whose acceptance_criteria is missing or blank.

    Queries the story partition through the DynamoDB gateway when ``stories``
    is omitted. Records whose ``acceptance_criteria`` field is missing, ``None``,
    an empty or whitespace-only string, or a list/tuple containing no non-blank
    string are included; records with populated acceptance criteria are
    excluded. Input records are never mutated and original order is preserved.
    """
    items = (
        stories
        if stories is not None
        else dynamo.query(
            settings.dynamo_table_name,
            key_condition_expression="app = :app",
            expression_attr_values={":app": STORY_PARTITION},
        )
    )
    updates: list[dict] = []
    for story in items or []:
        if not isinstance(story, dict):
            continue
        value = story.get("acceptance_criteria")
        if isinstance(value, str):
            has_criteria = bool(value.strip())
        elif isinstance(value, (list, tuple)):
            has_criteria = any(
                isinstance(entry, str) and entry.strip() for entry in value
            )
        else:
            has_criteria = False
        if not has_criteria:
            updates.append(story)
    return updates


async def apply_backfill_updates(
    apply: bool = False, stories: list[dict] | None = None
) -> int:
    """Write acceptance-criteria placeholders only when enabled and count successes."""
    try:
        records = build_backfill_updates(stories)
    except Exception as exc:
        logger.error("Failed to query backfill records: %s", exc)
        return 0
    if not apply:
        logger.info("dry-run: skipping backfill writes for %d records", len(records))
        return 0

    updates = 0
    for story in records:
        story_id = str(story.get("id") or story.get("identifier") or "")
        if not story_id:
            continue
        now = datetime.now(timezone.utc).isoformat()
        key = {"app": str(story.get("app") or STORY_PARTITION), "id": story_id}
        try:
            result = dynamo.update_item(
                settings.dynamo_table_name,
                key=key,
                update_expression=(
                    "SET acceptance_criteria = :criteria, updated_at = :updated_at"
                ),
                expression_attr_values={
                    ":criteria": "Acceptance criteria to be defined.",
                    ":updated_at": now,
                },
            )
            if inspect.isawaitable(result):
                await result
            updates += 1
            logger.info("Applied backfill update to %s", story_id)
        except Exception as exc:
            logger.error("Failed backfill update for %s: %s", story_id, exc)
            continue
    return updates


async def apply_unparented_stories_backfill(
    apply: bool = False, stories: list[dict] | None = None
) -> int:
    """Write acceptance-criteria placeholders to unparented stories when enabled.

    Skips stories that already have a parent and stories whose
    ``acceptance_criteria`` is already populated, so repeated ``--apply`` runs
    apply zero updates.
    """
    unparented = build_unparented_stories_backfill(stories)
    pending_ids = {id(story) for story in build_backfill_updates(unparented)}
    records = [story for story in unparented if id(story) in pending_ids]
    if not apply:
        logger.info(
            "dry-run: skipping unparented backfill writes for %d records", len(records)
        )
        return 0

    updates = 0
    for story in records:
        story_id = str(story.get("id") or story.get("identifier") or "")
        if not story_id:
            continue
        now = datetime.now(timezone.utc).isoformat()
        key = {"app": str(story.get("app") or STORY_PARTITION), "id": story_id}
        try:
            result = dynamo.update_item(
                settings.dynamo_table_name,
                key=key,
                update_expression=(
                    "SET acceptance_criteria = :criteria, updated_at = :updated_at"
                ),
                expression_attr_values={
                    ":criteria": "Acceptance criteria to be defined.",
                    ":updated_at": now,
                },
            )
            if inspect.isawaitable(result):
                await result
            updates += 1
            logger.info("Applied unparented backfill update to %s", story_id)
        except Exception as exc:
            logger.error("Failed unparented backfill update for %s: %s", story_id, exc)
            continue
    return updates


apply_unparented_backfill = apply_unparented_stories_backfill
run_unparented_backfill = apply_unparented_stories_backfill


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Backfill story acceptance criteria")
    parser.add_argument("--apply", action="store_true", default=False)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the acceptance-criteria backfill CLI."""
    args = build_parser().parse_args(argv)
    updates = asyncio.run(apply_backfill_updates(apply=args.apply))
    if args.apply:
        print(f"Applied {updates} changes")
    else:
        print("DRY RUN — no changes written")
    return 0


# ─── Health ────────────────────────────────────────


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


# ─── CRUD ──────────────────────────────────────────


@app.get("/{table}/item/{app}", response_model=ItemResponse, tags=["items"])
def get_item(
    table: str = Path(..., description="DynamoDB table name"),
    app: str = Path(..., description="Partition key value (app)"),
    id: str | None = None,
):
    key = _build_key(app, id)
    item = dynamo.get_item(table, key)
    if item is None:
        raise HTTPException(
            status_code=404, detail=f"Item with key {key} not found in {table}"
        )
    return ItemResponse(item=item)


@app.post("/{table}/item", response_model=ItemResponse, tags=["items"])
def put_item(
    table: str,
    item: dict,
):
    result = dynamo.put_item(table, item)
    return ItemResponse(item=result)


@app.put("/{table}/item", response_model=ItemResponse, tags=["items"])
def update_item(
    table: str,
    body: UpdateRequest,
):
    try:
        result = dynamo.update_item(
            table,
            key=body.key,
            update_expression=body.update_expression,
            expression_attr_values=body.expression_attr_values,
            expression_attr_names=body.expression_attr_names,
            condition_expression=body.condition_expression,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise HTTPException(
                status_code=409, detail="conditional check failed"
            ) from None
        raise
    if result is None:
        raise HTTPException(status_code=404, detail=f"Item not found in {table}")
    return ItemResponse(item=result)


@app.delete("/{table}/item/{app}", response_model=DeleteResponse, tags=["items"])
def delete_item(
    table: str,
    app: str,
    id: str | None = None,
):
    key = _build_key(app, id)
    dynamo.delete_item(table, key)
    return DeleteResponse(deleted=True)


# ─── Query / Scan ──────────────────────────────────


@app.post("/{table}/query", response_model=ItemListResponse, tags=["items"])
def query_items(
    table: str,
    body: QueryRequest,
):
    items = dynamo.query(
        table,
        key_condition_expression=body.key_condition_expression,
        expression_attr_values=body.expression_attr_values,
        expression_attr_names=body.expression_attr_names,
        filter_expression=body.filter_expression,
        index_name=body.index_name,
        limit=body.limit,
    )
    return ItemListResponse(items=items, count=len(items))


@app.post("/{table}/scan", response_model=ItemListResponse, tags=["items"])
def scan_items(
    table: str,
    body: ScanRequest,
):
    items = dynamo.scan(
        table,
        filter_expression=body.filter_expression,
        expression_attr_values=body.expression_attr_values,
        expression_attr_names=body.expression_attr_names,
        limit=body.limit,
    )
    return ItemListResponse(items=items, count=len(items))


if __name__ == "__main__":
    raise SystemExit(main())
