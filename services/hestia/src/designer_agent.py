"""Designer agent for reviewing Argus screenshots against the design wiki standards."""

import logging
from datetime import datetime, timezone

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
