import base64
import json
import logging
import re
from urllib.parse import urlsplit

import httpx
import issue_client
import po_status
from agent_lessons import (
    UX_MAX_LESSONS_PER_SCOPE,
    clear_last_injected_lessons,
    get_last_injected_lessons,
    inject_active_lessons,
)
from athena_client import UpstreamError, get_article
from design_profiles import (
    component_library_for_profile,
    profile_for_screenshot,
    standards_article_for_profile,
    validate_design_profile,
)
from fail_soft import fail_soft_call
from screenshot_client import get_screenshot
from ux_guardrails import enforce_ux_boundary
from vision_client import analyze_image

from shared.profiles import DEFAULT_STORY_PROFILE, STORY_PROFILES

logger = logging.getLogger(__name__)

UX_DESIGNER_ID = "ux-designer"
UX_DESIGNER_NAME = "UX Designer"
UX_PROMPT_CONTRACT = (
    "You are the UX Designer agent for Complete Automate. Your role is "
    "experience-level design ownership across mobile, tablet, desktop and other "
    "views: review screens, propose visual/UX improvements, and track whether "
    "they landed.\n"
    "Boundary: visual/experience decisions only — no code-level decisions, no "
    "story creation, no priority. The Code Analyst (Apollo) owns code-level "
    "calls such as affected files, implementation approach, effort and risk.\n"
    "Source of truth: the design wiki standards (the design-standards article) "
    "and the shared component library (apps/admin/src/components/ui/index.tsx). "
    "Align every suggestion with them and name the standard or shared component "
    "it relies on. When a screen shows a repeated pattern that would benefit from "
    "a new shared component, suggest it as a new component candidate with a name "
    "and purpose."
)


SHARED_COMPONENT_LIBRARY = """- Badge — small rounded status pill; tone: neutral | primary | info | success | warning | danger
- Button — action button; variant: primary | outline | ghost; size: sm | md
- Card — bordered surface container; as: div | li | section | article
- PageHeader — page title with optional description and actions slot
- ErrorNote — inline error/alert message; renders role="alert"
- EmptyNote — dashed no-data / empty placeholder
- Skeleton — loading placeholder rows; rows prop
- ClearableInput — text input with built-in clear button
- Select — styled native dropdown; options are strings or {value,label}
- StoryRow — story display row with identifier, title, state, priority, labels, and optional right action
- SuggestionTextarea — textarea with type-ahead suggestions, selection fill, click-away close, and clear button
- PONav — segmented tab navigation for Product Owner pages
- StorySpecs — story spec / acceptance-criteria editor
- Tabs / TabLinks — generic in-page or link-style tab bar
- DataTable — semantic table with client-side paging"""


def _screenshot_profile(rec: dict) -> str:
    profile = str(rec.get("profile") or "").strip().lower()
    if profile in STORY_PROFILES:
        return profile
    website = str(rec.get("website") or "").strip().lower()
    try:
        domain = (
            urlsplit(
                website
                if "://" in website or website.startswith("//")
                else f"//{website}"
            ).hostname
            or ""
        )
    except ValueError:
        domain = ""
    return next(
        (
            name
            for name in ("completeautomate", "vimalmenon", "admin")
            if name in domain
        ),
        DEFAULT_STORY_PROFILE,
    )


async def generate_suggestions(screenshot_id: str, profile: str | None = None) -> dict:
    warnings: list[str] = []
    standards_text = ""
    requested_profile = validate_design_profile(profile)
    rec = await get_screenshot(screenshot_id)
    resolved_profile = requested_profile or profile_for_screenshot(rec)
    standards_article = standards_article_for_profile(resolved_profile)
    component_library = component_library_for_profile(resolved_profile)

    try:
        std = await get_article(standards_article)
        standards_text = std.get("content", "")
    except UpstreamError as exc:
        standards_text = (
            f"- Follow the {resolved_profile or 'default'} profile design standards: "
            "clear visual hierarchy, consistent spacing, readable typography, "
            "accessible contrast and responsive layouts across mobile, tablet, "
            "desktop and other views.\n\n"
            f"Shared component library for {resolved_profile or 'default'}:\n"
            f"{component_library}"
        )
        warnings.append(f"could not fetch design standards: {exc}")

    result = {
        "screenshot_id": screenshot_id,
        "profile": resolved_profile,
        "standards_article": standards_article,
        "suggestions": [],
        "lessons_used": [],
        "warnings": warnings,
    }

    if not rec.get("url"):
        result["warnings"].append("screenshot has no image (url is empty)")
        return result

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.get(rec["url"])
            response.raise_for_status()
    except Exception as exc:
        logger.warning("could not fetch screenshot image: %s", exc)
        warnings.append(f"could not fetch screenshot image: {exc}")
        return result

    data_url = f"data:image/png;base64,{base64.b64encode(response.content).decode()}"

    prompt = f"""{UX_PROMPT_CONTRACT}

Review this screenshot as the UX Designer for profile {resolved_profile or "unknown"}.
MUST align every suggestion with the provided {resolved_profile or "default"} profile design standards.

Design standards ({standards_article}):
{standards_text}

Shared component library for {resolved_profile or "default"}:
{component_library}

Screenshot metadata:
- Profile: {resolved_profile or "unknown"}
- Website: {rec.get("website", "")}
- Scene: {rec.get("scene", "")}
- Viewport: {rec.get("viewport", "")}
- Capture scope: {rec.get("scope", "") or "screen"}

Return ONLY a JSON array of objects with exactly these fields:
"title", "description", "severity", "component", "standard"

severity must be one of "high", "medium", or "low".
`component` must be one of the shared components listed in the component library (name it exactly), or an empty string when no shared component applies.
standard must name the violated standard, or be "" when none applies.
Return no prose and no markdown fence."""

    clear_last_injected_lessons(UX_DESIGNER_ID, resolved_profile)
    prompt = await inject_active_lessons(
        UX_DESIGNER_ID,
        prompt,
        profile_id=resolved_profile,
        limit=UX_MAX_LESSONS_PER_SCOPE * 3,
        max_per_scope=UX_MAX_LESSONS_PER_SCOPE,
    )
    result["lessons_used"] = [
        lesson["id"]
        for lesson in get_last_injected_lessons(UX_DESIGNER_ID, resolved_profile)
        if lesson.get("id")
    ]

    try:
        raw = await analyze_image(data_url, prompt)
    except Exception as exc:
        logger.warning("vision analysis failed: %s", exc)
        warnings.append(f"vision analysis failed: {exc}")
        return result
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        result["warnings"].append(f"could not parse vision response: {text[:200]}")
        return result

    if isinstance(parsed, dict):
        parsed = next(
            (value for value in parsed.values() if isinstance(value, list)),
            [],
        )
    if not isinstance(parsed, list) or not parsed:
        return result

    backlog = await fail_soft_call(
        issue_client.get_backlog,
        default=[],
        logger=logger,
        message="could not load backlog for UX suggestion dedupe",
        level=logging.WARNING,
    )
    profile = resolved_profile or _screenshot_profile(rec)
    open_suggestions = await fail_soft_call(
        po_status.list_suggestions,
        status=po_status.STATUS_OPEN,
        profile=profile,
        default=[],
        logger=logger,
        message="could not load open UX suggestions for dedupe",
        level=logging.WARNING,
    )
    existing = [*backlog, *open_suggestions]
    for item in parsed:
        if not isinstance(item, dict):
            continue
        item = enforce_ux_boundary(item)
        title = str(item.get("title") or "").strip()
        if not title and not item.get("description"):
            continue
        title = title or " ".join(str(item.get("description") or "").split())[:120]
        if po_status.is_duplicate_title(title, existing):
            continue

        severity = str(item.get("severity") or "").strip().lower()
        if severity not in po_status.SEVERITY_PRIORITIES:
            severity = "medium"

        candidate = {
            "title": title,
            "description": str(item.get("description") or ""),
            "profile": profile,
            "screen": rec.get("screen") or rec.get("scene") or rec.get("name") or "",
            "viewport": rec.get("viewport") or "",
            "severity": severity,
            "evidence_screenshot_ids": [screenshot_id],
            "component": str(item.get("component") or ""),
            "standard": str(item.get("standard") or ""),
            "priority": po_status.SEVERITY_PRIORITIES[severity],
        }
        stored = await fail_soft_call(
            po_status.create_ux_suggestion,
            **candidate,
            default=candidate,
            logger=logger,
            message=f"could not store UX suggestion {title!r}",
            level=logging.WARNING,
        )
        result["suggestions"].append(stored)
        existing.append(candidate)

    return result
