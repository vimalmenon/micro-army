"""UI/UX improvement suggestions from a screenshot via DashScope qwen-vl-max."""

import base64
import json
import logging
import re

import httpx

from config import settings
from models import Suggestion

logger = logging.getLogger(__name__)


def _parse_suggestions(text: str) -> list[dict]:
    """Parse the vision model's JSON array of suggestions, returning [] on failure."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
    except json.JSONDecodeError:
        pass
    # Fallback: extract the first JSON array anywhere in the reply.
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, list):
                return [d for d in data if isinstance(d, dict)]
        except json.JSONDecodeError:
            pass
    return []


def _coerce(items: list[dict]) -> list[Suggestion]:
    """Coerce parsed dicts into Suggestion models, dropping incomplete entries."""
    result = []
    for item in items:
        area = str(item.get("area", "")).strip()
        severity = str(item.get("severity", "low")).strip().lower()
        finding = str(item.get("finding", "")).strip()
        recommendation = str(item.get("recommendation", "")).strip()
        if not area or not finding:
            continue
        if severity not in ("high", "medium", "low"):
            severity = "low"
        result.append(
            Suggestion(area=area, severity=severity, finding=finding, recommendation=recommendation)
        )
    return result


async def suggest_ui_improvements(png: bytes) -> list[Suggestion]:
    """Analyze a PNG screenshot and return structured UI/UX improvement suggestions.

    Fail-soft: returns [] when the vision model is unconfigured or errors.
    """
    if not settings.dashscope_api_key:
        logger.warning("DASHSCOPE_API_KEY not set; returning empty suggestions")
        return []

    b64 = base64.b64encode(png).decode()
    prompt = (
        "You are a senior UI/UX reviewer. Analyze this screenshot of a web page and "
        "suggest concrete improvements. Return ONLY a JSON array of objects, each with "
        '"area" (e.g. navigation, layout, color, typography, spacing, contrast), '
        '"severity" ("high"|"medium"|"low"), "finding" (what is wrong), and '
        '"recommendation" (how to fix it). Limit to at most 8 items.'
    )
    url = f"{settings.dashscope_base_url.rstrip('/')}/compatible-mode/v1/chat/completions"
    payload = {
        "model": settings.vision_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    },
                ],
            }
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.dashscope_api_key}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(url, json=payload, headers=headers)

    if resp.status_code != 200:
        logger.error("dashscope vision returned %s: %s", resp.status_code, resp.text[:300])
        return []

    data = resp.json()
    try:
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    except (KeyError, IndexError, TypeError):
        logger.error("unexpected dashscope response shape: %s", str(data)[:300])
        return []

    return _coerce(_parse_suggestions(content))
