"""DashScope vision model provider for UX reviews (COM-3).

Wraps the DashScope MultiModalConversation API to analyze UI screenshots
and return structured UX recommendations.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

# Structured prompt template for UX review
UX_REVIEW_PROMPT_TEMPLATE = """You are an expert UX/UI designer reviewing interface screenshots.

Analyze the provided image(s) and return a structured JSON response with the following fields:

1. design_pattern_consistency: Assessment of whether design patterns are consistent across the interface (string)
2. color_palette: Evaluation of color usage, contrast, and palette harmony (string)
3. typography: Assessment of font choices, sizes, readability, and hierarchy (string)
4. spacing: Evaluation of whitespace, padding, margins, and visual rhythm (string)
5. accessibility: Assessment of WCAG compliance, contrast ratios, and accessibility features (string)
6. overall_score: Overall UX quality score from 0-100 (integer)
7. recommendations: List of specific, actionable improvement suggestions (array of strings)

{context}

Return ONLY valid JSON with these exact fields. No markdown, no explanation outside the JSON.
"""


def call_vision_model(
    images: list[str],
    prompt: str | None = None,
    model: str = "qwen3-vl-plus",
    api_key: str | None = None,
) -> dict[str, Any]:
    """Call DashScope vision model with images and return structured analysis.

    Parameters
    ----------
    images:
        List of base64-encoded image strings.
    prompt:
        Custom prompt (defaults to UX_REVIEW_PROMPT_TEMPLATE).
    model:
        DashScope model name (default: qwen3-vl-plus).
    api_key:
        DashScope API key (defaults to DASHSCOPE_API_KEY env var).

    Returns
    -------
    dict with keys: design_pattern_consistency, color_palette, typography,
    spacing, accessibility, overall_score, recommendations.

    Raises
    ------
    RuntimeError
        If the API call fails or returns invalid JSON.
    """
    import dashscope
    from dashscope import MultiModalConversation

    # The SDK defaults to the China endpoint (dashscope.aliyuncs.com),
    # which rejects international API keys with 401. Pin the international
    # endpoint so intl keys authenticate correctly.
    dashscope.base_http_api_url = "https://dashscope-intl.aliyuncs.com/api/v1"

    if api_key is None:
        api_key = os.getenv("DASHSCOPE_API_KEY", "")

    if not api_key:
        raise RuntimeError("DASHSCOPE_API_KEY not configured")

    if prompt is None:
        prompt = UX_REVIEW_PROMPT_TEMPLATE

    # Build message content with images
    content = []
    for img_b64 in images:
        content.append({"image": f"data:image/png;base64,{img_b64}"})
    content.append({"text": prompt})

    messages = [{"role": "user", "content": content}]

    try:
        response = MultiModalConversation.call(
            model=model,
            messages=messages,
            api_key=api_key,
        )

        if response.status_code != 200:
            raise RuntimeError(
                f"DashScope API error: {response.status_code} - {response.message}"
            )

        # Extract text from response
        output_text = response.output.choices[0].message.content[0]["text"]

        # Parse JSON from response (may be wrapped in markdown code blocks)
        json_str = output_text.strip()
        if json_str.startswith("```"):
            # Remove markdown code blocks
            lines = json_str.split("\n")
            json_str = "\n".join(lines[1:-1])

        result = json.loads(json_str)

        # Validate required fields
        required = [
            "design_pattern_consistency",
            "color_palette",
            "typography",
            "spacing",
            "accessibility",
            "overall_score",
            "recommendations",
        ]
        for field in required:
            if field not in result:
                raise RuntimeError(f"Vision model response missing field: {field}")

        return result

    except Exception as exc:
        logger.error("Vision model call failed: %s", exc, exc_info=True)
        raise RuntimeError(f"Vision model call failed: {exc}") from exc


def build_ux_review_prompt(context: str | None = None) -> str:
    """Build the structured prompt for UX review.

    Parameters
    ----------
    context:
        Optional context about what's being reviewed.

    Returns
    -------
    Formatted prompt string.
    """
    context_section = ""
    if context:
        context_section = f"\nAdditional context: {context}\n"
    return UX_REVIEW_PROMPT_TEMPLATE.format(context=context_section)
