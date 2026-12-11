import base64
import json
import re

import httpx

from athena_client import UpstreamError, get_article
from screenshot_client import get_screenshot
from vision_client import analyze_image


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
            "- Keep layouts consistent, responsive, and accessible."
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

    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.get(rec["url"])

    data_url = f"data:image/png;base64,{base64.b64encode(response.content).decode()}"

    prompt = f"""You are a senior UI/UX designer reviewing this screenshot.
MUST align every suggestion with the provided design standards.

Design standards:
{standards_text}

Screenshot metadata:
- Website: {rec.get("website", "")}
- Scene: {rec.get("scene", "")}
- Viewport: {rec.get("viewport", "")}
- Capture scope: {rec.get("scope", "") or "screen"}

Return ONLY a JSON array of objects with exactly these fields:
"title", "description", "severity", "component", "standard"

severity must be one of "high", "medium", or "low".
standard must name the violated standard, or be "" when none applies.
Return no prose and no markdown fence."""

    raw = await analyze_image(data_url, prompt)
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
