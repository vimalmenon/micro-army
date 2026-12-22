import base64
import json
import logging
import re

import httpx

from agent_lessons import inject_active_lessons
from athena_client import UpstreamError, get_article
from screenshot_client import get_screenshot
from vision_client import analyze_image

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
    "it relies on."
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


async def generate_suggestions(screenshot_id: str) -> dict:
    warnings: list[str] = []
    standards_text = ""

    try:
        std = await get_article("design-standards")
        standards_text = std.get("content", "")
    except UpstreamError as exc:
        standards_text = (
            "- Maintain clear visual hierarchy and consistent spacing.\n"
            "- Ensure sufficient color contrast and readable typography.\n"
            "- Keep layouts consistent, responsive, and accessible.\n\n"
            "Shared component library:\n"
            f"{SHARED_COMPONENT_LIBRARY}"
        )
        warnings.append(f"could not fetch design standards: {exc}")

    rec = await get_screenshot(screenshot_id)
    result = {
        "screenshot_id": screenshot_id,
        "standards_article": "design-standards",
        "suggestions": [],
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

Review this screenshot as the UX Designer.
MUST align every suggestion with the provided design standards.

Design standards:
{standards_text}

Shared component library:
{SHARED_COMPONENT_LIBRARY}

Screenshot metadata:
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

    prompt = await inject_active_lessons(UX_DESIGNER_ID, prompt)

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
    if not isinstance(parsed, list):
        return result

    suggestions = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        if not item.get("title") and not item.get("description"):
            continue

        severity = item.get("severity", "medium")
        if severity not in {"high", "medium", "low"}:
            severity = "medium"

        suggestions.append(
            {
                "title": item.get("title", ""),
                "description": item.get("description", ""),
                "severity": severity,
                "component": item.get("component", ""),
                "standard": item.get("standard", ""),
            }
        )

    result["suggestions"] = suggestions
    return result
