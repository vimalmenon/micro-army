"""Designer agent for reviewing Argus screenshots against the design wiki standards."""

import logging
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any

import httpx
from athena_client import UpstreamError
from config import settings

from design_profiles import (
    profile_for_screenshot,
    require_profile,
    validate_design_profile,
)
from design_review_store import create_review, list_reviews, update_review
from design_suggest import (
    UX_DESIGNER_ID,
    UX_DESIGNER_NAME,
    UX_PROMPT_CONTRACT,
    generate_suggestions,
)
from fail_soft import fail_soft_call
from screenshot_client import get_screenshot, list_screenshots
from ux_guardrails import record_ux_review_audit

logger = logging.getLogger(__name__)


class VisualReviewError(UpstreamError):
    """Error during visual review operation."""
    pass


@dataclass
class VisualReviewResult:
    """Structured result from visual review operation."""
    review_id: str
    status: str
    story_id: str = ""
    recommendations: list[dict] = None
    error: str = ""

    def __post_init__(self):
        if self.recommendations is None:
            self.recommendations = []

    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)

AGENT_ID = UX_DESIGNER_ID
AGENT_NAME = UX_DESIGNER_NAME
AUTHOR = UX_DESIGNER_NAME
DEFAULT_LIMIT = 5
MAX_LIMIT = 25
TARGET_PREFIX = "screenshot:"


def review_target(screenshot_id: str) -> str:
    return f"{TARGET_PREFIX}{screenshot_id}"


def screenshot_label(rec: dict) -> str:
    return rec.get("scene") or rec.get("name") or rec.get("id") or "screenshot"


def format_review_content(screenshot: dict, result: dict) -> tuple[str, str]:
    suggestions = result.get("suggestions") or []
    warnings = result.get("warnings") or []
    screenshot_id = screenshot.get("id", "")
    decision = (
        f"Apply {len(suggestions)} UI/UX improvement"
        f"{'s' if len(suggestions) != 1 else ''}"
        if suggestions
        else "No UI/UX changes suggested"
    )
    lines = [
        f"Screenshot: {screenshot_label(screenshot)} ({screenshot_id})",
        *([f"Profile: {profile}"] if (profile := screenshot.get("profile")) else []),
        (
            f"Website: {screenshot.get('website') or 'unknown'} · "
            f"Viewport: {screenshot.get('viewport') or 'unknown'} · "
            f"Scope: {screenshot.get('scope') or 'screen'}"
        ),
        f"Standards article: {result.get('standards_article') or 'design-standards'}",
        "",
    ]
    if suggestions:
        lines.append("Suggestions:")
        for index, suggestion in enumerate(suggestions, 1):
            lines.append(
                f"{index}. [{suggestion.get('severity') or 'medium'}] "
                f"{suggestion.get('title') or ''} — {suggestion.get('description') or ''}"
            )
            parts = [
                (
                    f"Component: {suggestion.get('component')}"
                    if suggestion.get("component")
                    else ""
                ),
                (
                    f"Standard: {suggestion.get('standard')}"
                    if suggestion.get("standard")
                    else ""
                ),
            ]
            if any(parts):
                lines.append(f"   {' · '.join(part for part in parts if part)}")
    else:
        lines.append("No suggestions returned.")
    if warnings:
        lines.extend(["", "Warnings:", *[f"- {warning}" for warning in warnings]])
    return decision, "\n".join(lines).rstrip()


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def is_review_current(review: dict | None, screenshot: dict) -> bool:
    if review is None:
        return False
    screenshot_created = screenshot.get("created_at")
    if not screenshot_created:
        return True
    review_updated = review.get("updated_at")
    if not review_updated:
        return False
    review_time = parse_timestamp(review_updated)
    screenshot_time = parse_timestamp(screenshot_created)
    if review_time and screenshot_time:
        return review_time >= screenshot_time
    return str(review_updated) >= str(screenshot_created)


def find_review_for_screenshot(
    reviews: list[dict], screenshot_id: str, profile: str | None = None
) -> dict | None:
    wanted = validate_design_profile(profile) if profile is not None else None
    return next(
        (
            review
            for review in reviews
            if review.get("target") in {review_target(screenshot_id), screenshot_id}
            and (wanted is None or (review.get("profile") or "") == wanted)
        ),
        None,
    )


async def review_screenshot(
    screenshot: dict,
    existing: dict | None = None,
    force: bool = False,
    profile: str | None = None,
) -> dict:
    screenshot_id = screenshot.get("id", "")
    screenshot_profile = validate_design_profile(profile) or profile_for_screenshot(
        screenshot
    )
    screenshot = {**screenshot, "profile": screenshot_profile}
    if existing is not None and (existing.get("profile") or "") != screenshot_profile:
        existing = None
    if existing is not None and not force and is_review_current(existing, screenshot):
        return {
            "screenshot_id": screenshot_id,
            "action": "skipped",
            "review_id": existing.get("id", ""),
            "version": int(existing.get("version", 1) or 1),
            "suggestion_count": 0,
            "error": "",
        }

    result = await generate_suggestions(screenshot_id, profile=screenshot_profile)
    decision, rationale = format_review_content(screenshot, result)
    suggestions = result.get("suggestions") or []
    if existing is not None:
        updated = await update_review(
            existing["id"],
            decision=decision,
            rationale=rationale,
            author=AUTHOR,
            status="proposed",
        )
        action = "updated"
        review_id = updated.get("id", existing["id"])
        version = int(updated.get("version", int(existing.get("version", 1) or 1) + 1))
    else:
        created = await create_review(
            f"Design review: {screenshot_label(screenshot)}",
            target=review_target(screenshot_id),
            decision=decision,
            rationale=rationale,
            author=AUTHOR,
            profile=screenshot_profile,
        )
        action = "created"
        review_id = created.get("id", "")
        version = int(created.get("version", 1) or 1)

    await fail_soft_call(
        record_ux_review_audit,
        screenshot_profile,
        screen=screenshot.get("screen")
        or screenshot.get("scene")
        or screenshot.get("name")
        or "",
        viewport=screenshot.get("viewport") or "desktop",
        suggestion_ids=[item["id"] for item in suggestions if item.get("id")],
        lessons_used=result.get("lessons_used") or [],
        review_id=review_id,
        screenshot_id=screenshot_id,
        action=action,
        decision=decision,
        level=logging.WARNING,
    )
    return {
        "screenshot_id": screenshot_id,
        "action": action,
        "review_id": review_id,
        "version": version,
        "suggestion_count": len(suggestions),
        "error": "",
    }


async def run_designer_review(
    limit: int = DEFAULT_LIMIT,
    force: bool = False,
    screenshot_ids: list[str] | None = None,
    profile: str | None = None,
) -> dict:
    if not isinstance(limit, int):
        limit = DEFAULT_LIMIT
    limit = max(1, min(limit, MAX_LIMIT))
    requested_profile = require_profile(profile) if profile is not None else ""
    reviews = (
        await list_reviews(profile=requested_profile)
        if requested_profile
        else await list_reviews()
    )
    results = []
    errors = []
    skipped = 0

    if screenshot_ids is not None:
        ids = list(dict.fromkeys(screenshot_ids))[:MAX_LIMIT]
        screenshots = []
        for screenshot_id in ids:
            try:
                screenshots.append(await get_screenshot(screenshot_id))
            except Exception as exc:
                error = str(exc)
                results.append(
                    {
                        "screenshot_id": screenshot_id,
                        "action": "failed",
                        "review_id": "",
                        "version": 0,
                        "suggestion_count": 0,
                        "error": error,
                    }
                )
                errors.append(f"{screenshot_id}: {error}")
    else:
        screenshots = sorted(
            await list_screenshots(),
            key=lambda screenshot: screenshot.get("created_at") or "",
            reverse=True,
        )
        if force:
            selected = screenshots[:limit]
        else:
            if requested_profile:
                screenshots = [
                    shot
                    for shot in screenshots
                    if (profile_for_screenshot(shot) == requested_profile)
                ]
            pending = [
                screenshot
                for screenshot in screenshots
                if not is_review_current(
                    find_review_for_screenshot(
                        reviews,
                        screenshot.get("id", ""),
                        profile=requested_profile or profile_for_screenshot(screenshot),
                    ),
                    screenshot,
                )
            ]
            skipped = len(screenshots) - len(pending)
            selected = pending[:limit]
        screenshots = selected

    if requested_profile:
        screenshots = [
            shot
            for shot in screenshots
            if (profile_for_screenshot(shot) == requested_profile)
        ]
    for screenshot in screenshots:
        screenshot_id = screenshot.get("id", "")
        shot_profile = requested_profile or profile_for_screenshot(screenshot)
        existing = find_review_for_screenshot(
            reviews, screenshot_id, profile=shot_profile
        )
        try:
            result = await review_screenshot(
                screenshot, existing, force, profile=shot_profile or None
            )
        except Exception as exc:
            error = str(exc)
            result = {
                "screenshot_id": screenshot_id,
                "action": "failed",
                "review_id": "",
                "version": 0,
                "suggestion_count": 0,
                "error": error,
            }
            errors.append(f"{screenshot_id}: {error}")
        results.append(result)
        if result["action"] == "skipped":
            skipped += 1

    created = sum(result["action"] == "created" for result in results)
    updated = sum(result["action"] == "updated" for result in results)
    failed = sum(result["action"] == "failed" for result in results)
    summary = {
        "reviewed": created + updated,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "failed": failed,
        "results": results,
        "errors": errors,
    }
    logger.info(
        "designer review completed: reviewed=%s created=%s updated=%s skipped=%s failed=%s",
        summary["reviewed"],
        created,
        updated,
        skipped,
        failed,
    )
    return summary


# COM-6: Visual review integration with mnemosyne vision model
VISUAL_REVIEW_TIMEOUT = 30.0


def _mnemosyne_url(path: str) -> str:
    """Build full URL for mnemosyne API endpoint."""
    base = settings.mnemosyne_svc_url.rstrip("/")
    return f"{base}{path}"


def _mnemosyne_headers() -> dict[str, str]:
    """Build headers for mnemosyne API requests."""
    from shared.correlation import correlation_headers
    return correlation_headers(
        {
            "X-API-Key": settings.mnemosyne_api_key,
            "Content-Type": "application/json",
        }
    )


async def visual_review(
    image_keys: list[str],
    review_type: str,
    context: str,
    story_id: str = "",
) -> VisualReviewResult:
    """
    Submit images for visual review to mnemosyne vision model (COM-5 endpoint).

    This is an on-demand, non-blocking operation. The agent submits the review
    request and returns immediately with a review_id for later polling.

    Args:
        image_keys: List of image keys/identifiers to review (supports batch)
        review_type: Type of review (e.g., "single", "comparison", "batch")
        context: Context or instructions for the review
        story_id: Optional story ID to associate the review with

    Returns:
        VisualReviewResult with review_id and pending status

    Raises:
        VisualReviewError: If the API call fails
    """
    if not image_keys:
        raise VisualReviewError("image_keys must be a non-empty list")

    if not settings.mnemosyne_api_key:
        raise VisualReviewError("MNEMOSYNE_API_KEY not configured")

    payload = {
        "image_keys": image_keys,
        "review_type": review_type,
        "context": context,
    }
    if story_id:
        payload["story_id"] = story_id

    # COM-5 endpoint: POST /api/v1/stories/{id}/ux-review
    # If no story_id, use a placeholder or the first image key
    endpoint_id = story_id or image_keys[0]
    url = _mnemosyne_url(f"/api/v1/stories/{endpoint_id}/ux-review")

    try:
        async with httpx.AsyncClient(timeout=VISUAL_REVIEW_TIMEOUT) as client:
            response = await client.post(
                url,
                json=payload,
                headers=_mnemosyne_headers(),
            )
    except httpx.TimeoutException as exc:
        logger.warning("visual review request timed out")
        raise VisualReviewError("visual review request timed out") from exc
    except httpx.HTTPError as exc:
        logger.warning("visual review request failed: %s", exc)
        raise VisualReviewError(f"visual review request failed: {exc}") from exc

    if not 200 <= response.status_code < 300:
        detail = response.text.strip()
        message = f"mnemosyne returned {response.status_code}"
        raise VisualReviewError(f"{message}: {detail}" if detail else message)

    try:
        data = response.json()
    except (ValueError, TypeError) as exc:
        raise VisualReviewError("mnemosyne returned invalid JSON") from exc

    return VisualReviewResult(
        review_id=data.get("review_id", ""),
        status=data.get("status", "pending"),
        story_id=data.get("story_id", story_id),
    )


async def poll_visual_review(
    story_id: str,
    review_id: str,
) -> VisualReviewResult:
    """
    Poll for visual review results (COM-5 endpoint).

    Args:
        story_id: Story ID the review was submitted for
        review_id: Review ID returned from visual_review()

    Returns:
        VisualReviewResult with completed status and recommendations

    Raises:
        VisualReviewError: If the poll request fails
    """
    if not settings.mnemosyne_api_key:
        raise VisualReviewError("MNEMOSYNE_API_KEY not configured")

    # GET /api/v1/stories/{id}/ux-reviews/{review_id}
    url = _mnemosyne_url(f"/api/v1/stories/{story_id}/ux-reviews/{review_id}")

    try:
        async with httpx.AsyncClient(timeout=VISUAL_REVIEW_TIMEOUT) as client:
            response = await client.get(
                url,
                headers=_mnemosyne_headers(),
            )
    except httpx.TimeoutException as exc:
        logger.warning("visual review poll timed out")
        raise VisualReviewError("visual review poll timed out") from exc
    except httpx.HTTPError as exc:
        logger.warning("visual review poll failed: %s", exc)
        raise VisualReviewError(f"visual review poll failed: {exc}") from exc

    if not 200 <= response.status_code < 300:
        detail = response.text.strip()
        message = f"mnemosyne returned {response.status_code}"
        raise VisualReviewError(f"{message}: {detail}" if detail else message)

    try:
        data = response.json()
    except (ValueError, TypeError) as exc:
        raise VisualReviewError("mnemosyne returned invalid JSON") from exc

    recommendations = data.get("recommendations", [])
    if isinstance(recommendations, list):
        recommendations = interpret_recommendations(recommendations)

    return VisualReviewResult(
        review_id=data.get("review_id", review_id),
        status=data.get("status", "unknown"),
        story_id=data.get("story_id", story_id),
        recommendations=recommendations,
    )


def interpret_recommendations(raw_recommendations: list[dict]) -> list[dict]:
    """
    Convert raw API recommendations into actionable feedback.

    Takes the raw recommendation objects from the vision model and transforms
    them into structured, actionable feedback that other agents can consume.

    Args:
        raw_recommendations: List of raw recommendation dicts from API

    Returns:
        List of actionable feedback dicts with standardized fields
    """
    if not raw_recommendations:
        return []

    actionable = []
    for rec in raw_recommendations:
        if not isinstance(rec, dict):
            continue

        # Extract and normalize fields
        title = str(rec.get("title", "")).strip()
        description = str(rec.get("description", "")).strip()
        severity = str(rec.get("severity", "medium")).strip().lower()
        component = str(rec.get("component", "")).strip()
        standard = str(rec.get("standard", "")).strip()

        # Validate severity
        if severity not in ("high", "medium", "low"):
            severity = "medium"

        # Build actionable feedback
        action_item = {
            "title": title or "Untitled issue",
            "description": description,
            "severity": severity,
            "component": component,
            "standard": standard,
            "action": _generate_action(title, description, component, standard),
        }
        actionable.append(action_item)

    return actionable


def _generate_action(
    title: str,
    description: str,
    component: str,
    standard: str,
) -> str:
    """Generate a concrete action statement from recommendation details."""
    parts = []

    if component:
        parts.append(f"Update the {component}")
    elif title:
        parts.append(title)

    if standard:
        parts.append(f"to comply with {standard}")

    if description and description != title:
        if parts:
            parts.append(f"— {description}")
        else:
            parts.append(description)

    return " ".join(parts) if parts else "Review and address this issue"
