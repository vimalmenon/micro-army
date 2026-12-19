"""youtube-svc — YouTube video management, metadata store, and scheduling.

Videos are stored in DynamoDB (via dynamo-svc) with `app="youtube"`.
Video files are stored in S3 (via s3-svc) and uploaded to YouTube on demand.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import statistics
import sys
import tempfile
from collections.abc import Mapping
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Sequence

import httpx
from config import settings
from fastapi import FastAPI, HTTPException, Response
from models import (
    ContentStatusResponse,
    CreateVideoRequest,
    DeleteResponse,
    HealthResponse,
    MeasuredCost,
    PublishVideoRequest,
    ReportResponse,
    ScheduleVideoRequest,
    SpeechRequest,
    TtsSettings,
    UpdateVideoRequest,
    UploadResponse,
    VideoListResponse,
    VideoResponse,
    YouTubeChannelResponse,
    YouTubeCommentRequest,
    YouTubeMetadataUpdateRequest,
    YouTubePlaylistItem,
    YouTubeThumbnailUpdateRequest,
    YouTubeTranscriptEntry,
    YouTubeVideoDetail,
    YouTubeVideoListItem,
    YouTubeVideoStats,
    _now,
)

# YouTube API integration
from youtube import (
    get_channel_info,
    get_transcript,
    get_video_details,
    get_video_stats,
    list_channel_videos,
    list_playlists,
    post_comment,
    publish_video,
    set_video_thumbnail,
    update_video_metadata,
    upload_video,
)

from shared.correlation import CorrelationIdMiddleware, correlation_headers
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("orpheus")
logger = logging.getLogger(__name__)

APP_PARTITION = "youtube"


class ClioUnreachableError(RuntimeError):
    """Raised when the startup health check cannot reach a healthy Clio."""


def _parse_report_timestamp(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text)
    if isinstance(value, datetime):
        return value
    raise ValueError(f"unsupported timestamp type: {type(value).__name__}")


def _report_duration_values(records: Any) -> tuple[list[float], list[float]]:
    grooming: list[float] = []
    cycle: list[float] = []
    for record in records or ():
        if not isinstance(record, Mapping):
            continue
        start = _parse_report_timestamp(record.get("grooming_started_at"))
        end = _parse_report_timestamp(record.get("grooming_completed_at"))
        if start is not None and end is not None:
            grooming.append((end - start).total_seconds())
        start = _parse_report_timestamp(record.get("started_at"))
        end = _parse_report_timestamp(record.get("completed_at"))
        if start is not None and end is not None:
            cycle.append((end - start).total_seconds())
    return grooming, cycle


async def build_report_response(records: Any = None) -> ReportResponse:
    """Build a report response, logging malformed timestamp context fail-soft."""
    try:
        grooming, cycle = _report_duration_values(records)
        grooming_median = (
            float(statistics.median(grooming)) if len(grooming) >= 2 else None
        )
        grooming_mean = float(statistics.mean(grooming)) if len(grooming) >= 2 else None
        cycle_median = float(statistics.median(cycle)) if len(cycle) >= 2 else None
        cycle_mean = float(statistics.mean(cycle)) if len(cycle) >= 2 else None
        return ReportResponse(
            median_grooming_duration=grooming_median,
            mean_grooming_duration=grooming_mean,
            median_cycle_duration=cycle_median,
            mean_cycle_duration=cycle_mean,
        )
    except Exception as exc:
        offending = []
        for record in records or ():
            if isinstance(record, Mapping):
                for key in (
                    "grooming_started_at",
                    "grooming_completed_at",
                    "started_at",
                    "completed_at",
                ):
                    if record.get(key) not in (None, ""):
                        offending.append(f"{key}={record.get(key)!r}")
        logger.error(
            "Malformed report timestamps %s: %s",
            ", ".join(offending) or "none",
            exc,
        )
        return ReportResponse()


report_handler = build_report_response
generate_report = build_report_response


async def build_clio_startup_check(clio_url: str | None = None) -> dict[str, str]:
    """Check Clio's health endpoint before startup proceeds."""
    url = (
        clio_url or os.getenv("CLIO_SVC_URL", "http://clio.secrets.svc.cluster.local")
    ).rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{url}/health")
    except Exception as exc:
        raise ClioUnreachableError(
            f"Clio unreachable at startup: {url}: {exc}"
        ) from exc

    if response.status_code != 200:
        raise ClioUnreachableError(
            f"Clio unreachable at startup: {url} returned HTTP {response.status_code}"
        )
    return {"status": "ok", "url": url}


def _record_key(record: dict[str, Any]) -> str:
    """Return a non-sensitive app/id key identifying a batch record for logging."""
    app = str(record.get("app") or APP_PARTITION)
    identifier = str(record.get("identifier") or record.get("id") or "<unknown>")
    return f"{app}/{identifier}"


async def run_batch(
    records: list[dict[str, Any]],
    processor: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    *,
    startup_check: Callable[[], Awaitable[dict[str, str]]] | None = None,
    apply: bool = False,
) -> dict[str, int]:
    """Check startup, then process records independently.

    A supplied processor runs in either mode. The built-in writer runs only
    with apply enabled.
    """
    await (startup_check or build_clio_startup_check)()

    processed = failed = 0
    for record in records:
        try:
            if processor is not None:
                await processor(record)
            elif apply:
                # The batch opt-in does not affect REST writes.
                await _put_item(record)
                story_key = _record_key(record)
                logger.info("Applied put_item for %s", story_key)
        except Exception as exc:
            logger.error("Failed to process record: %s", exc)
            failed += 1
        else:
            processed += 1
    if not apply:
        print(f"DRY RUN — processed={processed} failed={failed}")
    return {"processed": processed, "failed": failed}


def build_batch_exit_status(summary: dict[str, int]) -> int:
    """Return a successful exit status if at least one record was processed."""
    processed = int(summary.get("processed", 0))
    return 0 if processed > 0 else 1


def build_run_summary_message(success_count: int, failure_count: int) -> str:
    """Build the final run summary line reporting success and failure counts."""
    return f"run summary: success={success_count} failed={failure_count}"


async def run_batch_with_exit(
    records: list[dict[str, Any]],
    processor: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    *,
    startup_check: Callable[[], Awaitable[dict[str, str]]] | None = None,
    apply: bool = False,
) -> int:
    """Run a batch, log its counters, and return its exit status."""
    summary = await run_batch(
        records, processor, startup_check=startup_check, apply=apply
    )
    exit_code = build_batch_exit_status(summary)
    logger.info(
        "batch finished: processed=%d failed=%d exit=%d",
        summary["processed"],
        summary["failed"],
        exit_code,
    )
    logger.info(build_run_summary_message(summary["processed"], summary["failed"]))
    return exit_code


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting orpheus...")
    yield
    logger.info("Shutting down orpheus...")


app = FastAPI(
    title="orpheus",
    description="YouTube video management — metadata store, scheduling, and upload via YouTube Data API",
    version="1.0.0",
    lifespan=lifespan,
)

# ─── Prometheus metrics ─────────────────────────
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


# ═══════════════════════════════════════════════
# Internal helpers
# ═══════════════════════════════════════════════


def _dynamo_url(path: str) -> str:
    return f"{settings.dynamo_svc_url.rstrip('/')}{path}"


def _s3_url(path: str) -> str:
    return f"{settings.s3_svc_url.rstrip('/')}/{path.lstrip('/')}"


async def _call_dynamo(method: str, path: str, json_body: dict | None = None) -> Any:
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
    url = _s3_url(path)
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
    body = {
        "filter_expression": "app = :app",
        "expression_attr_values": {":app": app},
    }
    data = await _call_dynamo("POST", "/vimal/scan", json_body=body)
    if isinstance(data, dict):
        return data.get("items", [])
    return []


async def _fetch_item(app: str, item_id: str) -> dict[str, Any] | None:
    try:
        data = await _call_dynamo("GET", f"/vimal/item/{app}?id={item_id}")
        if isinstance(data, dict) and "item" in data:
            return data["item"]
        return None
    except HTTPException:
        return None


async def _put_item(item: dict[str, Any]) -> dict:
    return await _call_dynamo("POST", "/vimal/item", json_body=item)


async def _delete_item(app: str, item_id: str) -> bool:
    try:
        await _call_dynamo("DELETE", f"/vimal/item/{app}?id={item_id}")
        return True
    except HTTPException:
        return False


async def _download_s3_to_temp(s3_key: str) -> str:
    """Download a file from S3 (via atlas) to a temp file and return the path.

    S3 key format from atlas: ``{prefix}/{key}/{name}`` (e.g. ``videos/mykey/video.mp4``).
    Atlas internal download uses ``name`` and ``key`` query params separately.
    """
    parts = s3_key.split("/")
    if len(parts) >= 3:
        name = parts[-1]
        key = parts[-2]
    elif len(parts) == 2:
        name = parts[1]
        key = parts[0]
    else:
        name = parts[0]
        key = None
        params = {"name": name}
        url = _s3_url("bytes")
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, params=params, headers=correlation_headers())
        if resp.status_code == 404:
            raise HTTPException(status_code=404, detail=f"S3 key '{s3_key}' not found")
        if resp.status_code != 200:
            raise HTTPException(
                status_code=502,
                detail=f"Failed to download from S3: {resp.status_code}",
            )
        suffix = os.path.splitext(name)[1] or ".tmp"
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        tmp.write(resp.content)
        tmp.close()
        return tmp.name

    params = {"name": name, "key": key}
    url = _s3_url("bytes")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, params=params, headers=correlation_headers())

    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail=f"S3 key '{s3_key}' not found")
    if resp.status_code != 200:
        logger.error("s3-svc GET /bytes → %s: %s", resp.status_code, resp.text[:300])
        raise HTTPException(
            status_code=502, detail=f"Failed to download from S3: {resp.status_code}"
        )

    suffix = os.path.splitext(name)[1] or ".tmp"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp.write(resp.content)
    tmp.close()
    return tmp.name


# ═══════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════

# ─── Health ─────────────────────────────────────


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    return HealthResponse()


# ─── Create video entry ─────────────────────────


@app.post("/videos", response_model=VideoResponse, status_code=201, tags=["videos"])
async def create_video(body: CreateVideoRequest):
    """Create a new video metadata entry (not yet uploaded to YouTube)."""
    now = _now()
    item = {
        "app": APP_PARTITION,
        "id": body.id,
        "title": body.title.strip(),
        "description": body.description.strip(),
        "tags": body.tags,
        "category_id": body.category_id,
        "privacy_status": body.privacy_status,
        "status": "draft",
        "youtube_id": "",
        "s3_key": body.s3_key,
        "thumbnail_s3_key": body.thumbnail_s3_key,
        "scheduled_at": "",
        "error_message": "",
        "created_at": now,
        "updated_at": now,
    }

    try:
        await _put_item(item)
    except HTTPException:
        raise

    logger.info("Video created: id=%s title=%s", item["id"], item["title"])
    return VideoResponse.from_dynamo(item)


# ─── List videos ────────────────────────────────


@app.get("/videos", response_model=VideoListResponse, tags=["videos"])
async def list_videos(status: str | None = None):
    """List all videos, optionally filtered by status."""
    items = await _fetch_all_items()
    videos = [VideoResponse.from_dynamo(i) for i in items]

    if status:
        videos = [v for v in videos if v.status == status]

    return VideoListResponse(videos=videos, count=len(videos))


@app.get("/content/status", response_model=ContentStatusResponse, tags=["content"])
async def content_status():
    """Return aggregate publish status counts across all videos."""
    items = await _fetch_all_items()
    by_status: dict[str, int] = {}
    for item in items:
        s = item.get("status", "draft")
        by_status[s] = by_status.get(s, 0) + 1
    return ContentStatusResponse(
        total=len(items), by_status=by_status, statuses=sorted(by_status.keys())
    )


# ─── Get single video ───────────────────────────


@app.get("/videos/{video_id}", response_model=VideoResponse, tags=["videos"])
async def get_video(video_id: str):
    """Get a single video entry by its internal ID."""
    item = await _fetch_item(APP_PARTITION, video_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Video '{video_id}' not found")
    return VideoResponse.from_dynamo(item)


# ─── Update video ───────────────────────────────


@app.put("/videos/{video_id}", response_model=VideoResponse, tags=["videos"])
async def update_video(video_id: str, body: UpdateVideoRequest):
    """Update an existing video entry. Only provided fields are changed."""
    existing = await _fetch_item(APP_PARTITION, video_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Video '{video_id}' not found")

    now = _now()
    if body.title is not None:
        existing["title"] = body.title.strip()
    if body.description is not None:
        existing["description"] = body.description.strip()
    if body.tags is not None:
        existing["tags"] = body.tags
    if body.category_id is not None:
        existing["category_id"] = body.category_id
    if body.privacy_status is not None:
        existing["privacy_status"] = body.privacy_status
    if body.s3_key is not None:
        existing["s3_key"] = body.s3_key
    if body.thumbnail_s3_key is not None:
        existing["thumbnail_s3_key"] = body.thumbnail_s3_key
    existing["updated_at"] = now

    await _put_item(existing)
    logger.info("Video updated: id=%s", video_id)
    return VideoResponse.from_dynamo(existing)


# ─── Delete video ───────────────────────────────


@app.delete("/videos/{video_id}", response_model=DeleteResponse, tags=["videos"])
async def delete_video(video_id: str):
    """Delete a video entry."""
    existing = await _fetch_item(APP_PARTITION, video_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Video '{video_id}' not found")

    deleted = await _delete_item(APP_PARTITION, video_id)
    if not deleted:
        raise HTTPException(
            status_code=500, detail="Failed to delete video from database"
        )

    logger.info("Video deleted: id=%s", video_id)
    return DeleteResponse(deleted=True, id=video_id)


# ─── Schedule video ─────────────────────────────


@app.put(
    "/videos/{video_id}/schedule", response_model=VideoResponse, tags=["scheduling"]
)
async def schedule_video(video_id: str, body: ScheduleVideoRequest):
    """Set the scheduled upload time for a video."""
    existing = await _fetch_item(APP_PARTITION, video_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Video '{video_id}' not found")

    # Validate the datetime string
    try:
        datetime.fromisoformat(body.scheduled_at)
    except ValueError:
        raise HTTPException(
            status_code=400, detail="Invalid datetime format. Use ISO 8601."
        )

    now = _now()
    existing["scheduled_at"] = body.scheduled_at
    existing["status"] = "scheduled"
    existing["updated_at"] = now

    await _put_item(existing)
    logger.info("Video scheduled: id=%s scheduled_at=%s", video_id, body.scheduled_at)
    return VideoResponse.from_dynamo(existing)


# ─── Upload to YouTube ──────────────────────────


@app.post("/videos/{video_id}/upload", response_model=UploadResponse, tags=["youtube"])
async def upload_to_youtube(video_id: str):
    """Upload a video to YouTube. Video file must already be in S3.

    Downloads the video from S3 (via atlas), then uploads to YouTube via the Data API.
    The DynamoDB record is automatically updated with the YouTube ID.
    """
    existing = await _fetch_item(APP_PARTITION, video_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Video '{video_id}' not found")

    if not existing.get("s3_key"):
        raise HTTPException(
            status_code=400,
            detail="No video file in S3. Set s3_key first via PUT /videos/{id} or set it on creation.",
        )

    try:
        local_path = await _download_s3_to_temp(existing["s3_key"])
        result = upload_video(
            video_path=local_path,
            title=existing.get("title", "Untitled"),
            description=existing.get("description", ""),
            tags=existing.get("tags", []),
            category_id=existing.get("category_id", "22"),
            privacy_status=existing.get("privacy_status", "private"),
            scheduled_at=existing.get("scheduled_at") or None,
        )
        os.unlink(local_path)

        # Update DynamoDB record
        now = _now()
        existing["youtube_id"] = result["video_id"]
        existing["status"] = "uploaded"
        existing["updated_at"] = now
        await _put_item(existing)

        return UploadResponse(
            success=True,
            youtube_id=result["video_id"],
            video_url=result.get("video_url", f"https://youtu.be/{result['video_id']}"),
            message=f"Video uploaded: {result.get('title', existing['title'])}",
        )
    except Exception as e:
        logger.error("Upload error for %s: %s", video_id, e)
        raise HTTPException(status_code=502, detail=f"Upload failed: {str(e)[:200]}")


@app.post("/videos/{video_id}/publish", response_model=VideoResponse, tags=["content"])
async def publish_video_endpoint(video_id: str, body: PublishVideoRequest):
    """Publish an uploaded video to YouTube (set privacy status) and update the local record."""
    existing = await _fetch_item(APP_PARTITION, video_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Video '{video_id}' not found")
    if not existing.get("youtube_id"):
        raise HTTPException(
            status_code=400,
            detail="Video not uploaded yet. Upload first via POST /videos/{id}/upload.",
        )
    try:
        publish_video(existing["youtube_id"], body.privacy_status)
    except Exception as e:
        logger.error("Publish error for %s: %s", video_id, e)
        raise HTTPException(status_code=502, detail=f"Publish failed: {str(e)[:200]}")
    now = _now()
    existing["privacy_status"] = body.privacy_status
    existing["status"] = "published"
    existing["scheduled_at"] = ""
    existing["updated_at"] = now
    await _put_item(existing)
    logger.info("Video published: id=%s privacy=%s", video_id, body.privacy_status)
    return VideoResponse.from_dynamo(existing)


# ═══════════════════════════════════════════════
# Routes — YouTube Data API
# ═══════════════════════════════════════════════


@app.get(
    "/youtube/channel/{channel_id}",
    response_model=YouTubeChannelResponse,
    tags=["youtube"],
)
async def youtube_channel_info(channel_id: str):
    """Get detailed information about a YouTube channel."""
    try:
        info = get_channel_info(channel_id)
        return YouTubeChannelResponse(**info)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Channel info error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


@app.get(
    "/youtube/channel/{channel_id}/videos",
    response_model=list[YouTubeVideoListItem],
    tags=["youtube"],
)
async def youtube_channel_videos(channel_id: str, max_results: int = 50):
    """List all videos from a channel."""
    try:
        videos = list_channel_videos(channel_id, max_results=min(max_results, 200))
        return [YouTubeVideoListItem(**v) for v in videos]
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Channel videos error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


@app.get(
    "/youtube/channel/{channel_id}/playlists",
    response_model=list[YouTubePlaylistItem],
    tags=["youtube"],
)
async def youtube_channel_playlists(channel_id: str, max_results: int = 50):
    """List all playlists from a channel."""
    try:
        playlists = list_playlists(channel_id, max_results=min(max_results, 200))
        return [YouTubePlaylistItem(**p) for p in playlists]
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Playlist list error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


@app.get(
    "/youtube/video/{video_id}", response_model=YouTubeVideoDetail, tags=["youtube"]
)
async def youtube_video_detail(video_id: str):
    """Get detailed information about a specific YouTube video."""
    try:
        detail = get_video_details(video_id)
        return YouTubeVideoDetail(**detail)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Video detail error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


@app.get(
    "/youtube/video/{video_id}/stats",
    response_model=YouTubeVideoStats,
    tags=["youtube"],
)
async def youtube_video_stats(video_id: str):
    """Get statistics for a video (views, likes, comments)."""
    try:
        stats = get_video_stats(video_id)
        return YouTubeVideoStats(**stats)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Video stats error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


@app.get(
    "/youtube/video/{video_id}/transcript",
    response_model=list[YouTubeTranscriptEntry],
    tags=["youtube"],
)
async def youtube_video_transcript(video_id: str):
    """Get the transcript/captions for a video."""
    try:
        entries = get_transcript(video_id)
        return [YouTubeTranscriptEntry(**e) for e in entries]
    except Exception as e:
        logger.warning("Transcript error for %s: %s", video_id, e)
        return []


@app.patch("/youtube/video/{video_id}/metadata", tags=["youtube"])
async def youtube_update_metadata(video_id: str, body: YouTubeMetadataUpdateRequest):
    """Update a video's title, description, tags, or category on YouTube."""
    try:
        result = update_video_metadata(
            video_id=video_id,
            title=body.title,
            description=body.description,
            tags=body.tags,
            category_id=body.category_id,
        )
        return {"success": result, "video_id": video_id}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Metadata update error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


@app.post("/youtube/video/{video_id}/thumbnail", tags=["youtube"])
async def youtube_set_thumbnail(video_id: str, body: YouTubeThumbnailUpdateRequest):
    """Set a custom thumbnail for a video. The image file must already be in S3."""
    try:
        local_path = await _download_s3_to_temp(body.s3_key)
        try:
            result = set_video_thumbnail(video_id, local_path)
            return {"success": result, "video_id": video_id}
        finally:
            os.unlink(local_path)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Thumbnail set error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


@app.post("/youtube/video/{video_id}/comment", tags=["youtube"])
async def youtube_post_comment(video_id: str, body: YouTubeCommentRequest):
    """Post a top-level comment on a video."""
    try:
        result = post_comment(video_id, body.text)
        return {"success": result, "video_id": video_id}
    except Exception as e:
        logger.error("Comment post error: %s", e)
        raise HTTPException(status_code=502, detail=f"YouTube API error: {str(e)}")


class TtsUpstreamError(RuntimeError):
    """Raised when the configured TTS provider fails or is unavailable."""


def build_tts_settings(secrets: Mapping[str, str] | None = None) -> TtsSettings:
    """Build provider-agnostic settings from Infisical-managed secrets.

    Use the supplied mapping or read environment variables injected by Kubernetes
    from Infisical-managed secrets. Never read secrets from git or Telegram.
    """
    return (
        TtsSettings.from_env()
        if secrets is None
        else TtsSettings.from_infisical(secrets)
    )


def build_tts_payload(
    settings: TtsSettings,
    text: str,
    *,
    model: str = "tts-1",
    voice: str = "alloy",
    response_format: str = "mp3",
) -> dict[str, Any]:
    return settings.speech_payload(
        text, model=model, voice=voice, response_format=response_format
    )


async def synthesize_speech(
    text: str,
    *,
    model: str = "tts-1",
    voice: str = "alloy",
    response_format: str = "mp3",
    settings: TtsSettings | None = None,
    secrets: Mapping[str, str] | None = None,
) -> bytes:
    resolved = settings if settings is not None else build_tts_settings(secrets)
    if not resolved.is_configured:
        raise TtsUpstreamError(f"TTS provider '{resolved.provider}' is not configured")

    try:
        return await _synthesize_with_provider(
            resolved, text, model=model, voice=voice, response_format=response_format
        )
    except TtsUpstreamError as primary_exc:
        fallback = _kokoro_fallback_settings(resolved)
        if fallback is None:
            raise
        logger.warning(
            "TTS provider %s failed; falling back to Kokoro: %s",
            resolved.provider,
            primary_exc,
        )
        return await _synthesize_with_provider(
            fallback, text, model=model, voice=voice, response_format=response_format
        )


def _kokoro_fallback_settings(settings: TtsSettings) -> TtsSettings | None:
    """Return Kokoro settings when an Azure primary has a fallback URL."""
    if settings.provider != "azure":
        return None
    if not settings.kokoro_base_url.strip():
        return None
    return TtsSettings(provider="kokoro", kokoro_base_url=settings.kokoro_base_url)


async def _synthesize_with_provider(
    resolved: TtsSettings,
    text: str,
    *,
    model: str,
    voice: str,
    response_format: str,
) -> bytes:
    """Request audio from one provider and log the upstream outcome."""
    payload = build_tts_payload(
        resolved, text, model=model, voice=voice, response_format=response_format
    )
    headers = dict(correlation_headers())
    if resolved.api_key:
        headers["Authorization"] = f"Bearer {resolved.api_key}"

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                resolved.speech_endpoint, json=payload, headers=headers
            )
    except httpx.HTTPError as exc:
        logger.error("TTS provider %s request failed: %s", resolved.provider, exc)
        raise TtsUpstreamError(f"TTS provider request failed: {exc}") from exc

    if not 200 <= resp.status_code < 300:
        logger.error(
            "TTS provider %s returned %s: %s",
            resolved.provider,
            resp.status_code,
            getattr(resp, "text", "")[:200],
        )
        raise TtsUpstreamError(f"TTS provider returned {resp.status_code}")

    logger.info(
        "TTS synthesized with provider=%s endpoint=%s bytes=%s",
        resolved.provider,
        resolved.speech_endpoint,
        len(resp.content),
    )
    return resp.content


@app.post("/tts/speech", tags=["tts"])
async def tts_speech(body: SpeechRequest) -> Response:
    """Synthesize speech audio using the configured TTS provider (OpenAI-compatible shape)."""
    try:
        audio = await synthesize_speech(
            body.input,
            model=body.model,
            voice=body.voice,
            response_format=body.response_format,
        )
    except Exception as exc:
        logger.error("TTS synthesis failed: %s", exc)
        raise HTTPException(
            status_code=502, detail=f"TTS synthesis failed: {exc}"
        ) from exc
    return Response(content=audio, media_type=f"audio/{body.response_format}")


# Published TTS billing rates in USD per 1,000,000 characters.
TTS_COST_PER_MILLION_CHARS: dict[str, float] = {
    "azure": 15.0,
    "kokoro": 0.0,
}


async def build_tts_cost_measurement(
    text: str,
    *,
    client: Callable[..., Awaitable[bytes]] | None = None,
    voice: str | None = None,
    response_format: str = "mp3",
    settings: TtsSettings | None = None,
    secrets: Mapping[str, str] | None = None,
) -> MeasuredCost:
    """Render a script through the provider and measure its real billed cost.

    Calls the provider client (``synthesize_speech`` unless ``client`` is
    supplied) with the full script, then records the actual character count
    sent and the billed cost at the chosen provider's published rate. Upstream
    failures are logged via ``logger.error`` and degrade to a zero-cost
    measurement instead of raising.
    """
    resolved = settings if settings is not None else build_tts_settings(secrets)
    script = text.strip()
    character_count = len(script)
    synthesize = client if client is not None else synthesize_speech
    try:
        await synthesize(
            script,
            voice=voice or "alloy",
            response_format=response_format,
            settings=resolved,
        )
    except Exception as exc:
        logger.error(
            "TTS cost measurement failed for provider %s: %s",
            resolved.provider,
            exc,
        )
        character_count = 0

    billed_cost = round(
        character_count
        * TTS_COST_PER_MILLION_CHARS.get(resolved.provider, 0.0)
        / 1_000_000,
        6,
    )
    timestamp = _now()
    return MeasuredCost(
        character_count=character_count,
        billed_cost=billed_cost,
        audio_format=response_format,
        created_at=timestamp,
        updated_at=timestamp,
    )


@app.post("/tts/measure", response_model=MeasuredCost, tags=["tts"])
async def measure_tts_cost(body: SpeechRequest) -> MeasuredCost:
    """Return measured TTS billing details for a speech request."""
    return await build_tts_cost_measurement(
        body.input,
        voice=body.voice,
        response_format=body.response_format,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for batch processing."""
    parser = argparse.ArgumentParser(description="Orpheus batch processor.")
    parser.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Write records to Clio KV (default: dry-run).",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    records: list[dict[str, Any]] | None = None,
    processor: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
) -> int:
    """Check Clio, optionally process a batch, and return a CLI exit code."""
    args = build_parser().parse_args(list(argv) if argv is not None else [])
    try:
        if records is not None:
            return asyncio.run(
                run_batch_with_exit(records, processor, apply=args.apply)
            )
        asyncio.run(build_clio_startup_check())
    except ClioUnreachableError as exc:
        logger.error("startup Clio check failed: %s", exc)
        return 1
    if not args.apply:
        print("DRY RUN — processed=0 failed=0")
    logger.info(build_run_summary_message(0, 0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
