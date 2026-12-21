import logging
from datetime import datetime, timezone

import httpx
from athena_client import UpstreamError
from config import settings
from design_suggest import generate_suggestions

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

SUGGESTIONS_APP = "screenshot-suggestions"
CAPTURE_SUGGESTIONS_APP = SUGGESTIONS_APP
FATAL_WARNING_PREFIXES = (
    "vision analysis failed",
    "could not fetch screenshot image",
    "screenshot has no image",
    "could not parse vision response",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_suggestions(items) -> list[dict]:
    suggestions = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "")
        description = str(item.get("description") or "")
        if not (title or description):
            continue
        severity = item.get("severity")
        suggestions.append(
            {
                "title": title,
                "description": description,
                "severity": (
                    severity if severity in ("high", "medium", "low") else "medium"
                ),
                "component": str(item.get("component") or ""),
                "standard": str(item.get("standard") or ""),
            }
        )
    return suggestions


def _fatal_error(warnings: list[str]) -> str:
    return next(
        (
            warning
            for warning in warnings
            if warning.lower().startswith(FATAL_WARNING_PREFIXES)
        ),
        "",
    )


async def _put_item(item: dict) -> tuple[dict | None, str | None]:
    try:
        url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=item, headers=correlation_headers())
        if resp.status_code == 200:
            return item, None
        error = f"clio put screenshot suggestions returned {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:
        error = str(exc)
    logger.warning("failed to persist screenshot suggestions: %s", error)
    return None, error


async def generate_capture_suggestions(screenshot_id: str, *, generator=None) -> dict:
    screenshot_id = screenshot_id.strip()
    if not screenshot_id:
        raise ValueError("screenshot_id is required")

    gen = generator or generate_suggestions
    generation_error = ""
    try:
        result = await gen(screenshot_id)
    except Exception as exc:
        logger.warning("suggestion generation failed for %s: %s", screenshot_id, exc)
        result = {}
        generation_error = str(exc) or type(exc).__name__

    suggestions = normalize_suggestions(result.get("suggestions") or [])
    warnings = [str(w) for w in (result.get("warnings") or [])]
    standards_article = str(result.get("standards_article") or "design-standards")
    error = generation_error or _fatal_error(warnings)
    status = "failed" if error else "done"
    now = _now()
    item = {
        "app": SUGGESTIONS_APP,
        "id": screenshot_id,
        "screenshot_id": screenshot_id,
        "status": status,
        "suggestions": suggestions,
        "suggestion_count": len(suggestions),
        "error": error or None,
        "warnings": warnings,
        "standards_article": standards_article,
        "model": getattr(settings, "dashscope_vision_model", None) or "qwen3-vl-plus",
        "generated_at": now,
        "updated_at": now,
        "created_at": now,
    }
    saved, persist_error = await _put_item(item)
    return {
        "screenshot_id": screenshot_id,
        "status": status,
        "suggestions": suggestions,
        "error": error or None,
        "warnings": warnings,
        "standards_article": standards_article,
        "persisted": saved is not None,
        "persist_error": persist_error,
    }


async def get_capture_suggestions(screenshot_id: str) -> dict | None:
    screenshot_id = screenshot_id.strip()
    if not screenshot_id:
        return None

    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{SUGGESTIONS_APP}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url, params={"id": screenshot_id}, headers=correlation_headers()
            )
    except Exception as exc:
        logger.warning("clio get screenshot suggestions failed: %s", exc)
        raise UpstreamError(f"clio get screenshot suggestions failed: {exc}") from exc
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.error("clio get screenshot suggestions returned %s", resp.status_code)
        raise UpstreamError(
            f"clio get screenshot suggestions returned {resp.status_code}"
        )
    item = resp.json().get("item")
    if not isinstance(item, dict):
        return None
    return {k: v for k, v in item.items() if k != "app"}
