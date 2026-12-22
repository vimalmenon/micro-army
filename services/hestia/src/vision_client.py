import asyncio
import base64
import logging
import os

import httpx

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

DEFAULT_VISION_PROMPT = (
    "Review this UI screenshot. Suggest actionable improvements to layout, "
    "visual hierarchy, readability, and accessibility."
)
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_TIMEOUT_SECONDS = 120.0
VISION_TIMEOUT_SECONDS = DEFAULT_TIMEOUT_SECONDS


class VisionError(UpstreamError):
    pass


VisionClientError = DashScopeError = VisionError


def _timeout(timeout: float | None = None) -> float:
    if timeout is None or not timeout > 0:
        configured = os.getenv("DASHSCOPE_VISION_TIMEOUT_SECONDS")
        try:
            timeout = (
                float(configured)
                if configured is not None
                else settings.dashscope_vision_timeout_seconds
            )
        except ValueError as exc:
            raise VisionError(
                "DASHSCOPE_VISION_TIMEOUT_SECONDS must be a number"
            ) from exc
    return min(MAX_TIMEOUT_SECONDS, max(0.1, timeout))


def _configured_key() -> str:
    return (
        settings.dashscope_api_key.strip() or os.getenv("DASHSCOPE_API_KEY", "").strip()
    )


def _api_key() -> str:
    key = _configured_key()
    if not key:
        raise VisionError("DASHSCOPE_API_KEY is not configured")
    return key


def _model() -> str:
    return settings.dashscope_vision_model or "qwen3-vl-plus"


def _redact(text: str, key: str) -> str:
    return text.replace(key, "[redacted]") if key else text


async def analyze_image(
    data_url: str,
    prompt: str = DEFAULT_VISION_PROMPT,
    *,
    timeout: float | None = None,
    model: str | None = None,
) -> str:
    if not isinstance(data_url, str) or not data_url.strip():
        raise VisionError("image URL must be a non-empty string")

    key = _api_key()
    request_timeout = _timeout(timeout)
    url = f"{settings.dashscope_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model or _model(),
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=request_timeout) as client:
            # HTTPX timeouts are per phase; also limit the entire POST.
            resp = await asyncio.wait_for(
                client.post(url, json=payload, headers=headers), timeout=request_timeout
            )
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        logger.warning("dashscope vision request timed out")
        raise VisionError("dashscope vision request timed out") from exc
    except httpx.HTTPError as exc:
        raise VisionError(
            f"dashscope vision request failed: {_redact(str(exc), key)}"
        ) from exc

    if resp.status_code != 200:
        logger.warning(
            "dashscope returned %s: %s", resp.status_code, _redact(resp.text, key)[:300]
        )
        raise VisionError(f"dashscope returned {resp.status_code}")

    try:
        data = resp.json()
    except (ValueError, TypeError) as exc:
        raise VisionError("dashscope returned invalid JSON") from exc

    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise VisionError("dashscope returned malformed payload") from exc
    if isinstance(content, list):
        content = "\n".join(
            part["text"].strip()
            for part in content
            if isinstance(part, dict)
            and part.get("type", "text") == "text"
            and isinstance(part.get("text"), str)
            and part["text"].strip()
        )
    if not isinstance(content, str) or not content.strip():
        raise VisionError("dashscope returned malformed payload")
    return _redact(content.strip(), key)


async def analyze_images(
    data_urls: list[str],
    prompt: str = DEFAULT_VISION_PROMPT,
    *,
    timeout: float | None = None,
    model: str | None = None,
) -> str:
    """Send one or more images to the vision model in a single request."""
    if not isinstance(data_urls, list) or not data_urls:
        raise VisionError("image URL list must be non-empty")
    clean_urls = []
    for data_url in data_urls:
        if not isinstance(data_url, str) or not data_url.strip():
            raise VisionError("image URL must be a non-empty string")
        clean_urls.append(data_url)
    key = _api_key()
    request_timeout = _timeout(timeout)
    url = f"{settings.dashscope_base_url.rstrip('/')}/chat/completions"
    content = [
        {"type": "image_url", "image_url": {"url": data_url}} for data_url in clean_urls
    ]
    content.append({"type": "text", "text": prompt})
    payload = {
        "model": model or _model(),
        "messages": [{"role": "user", "content": content}],
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=request_timeout) as client:
            resp = await asyncio.wait_for(
                client.post(url, json=payload, headers=headers), timeout=request_timeout
            )
    except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
        logger.warning("dashscope vision request timed out")
        raise VisionError("dashscope vision request timed out") from exc
    except httpx.HTTPError as exc:
        raise VisionError(
            f"dashscope vision request failed: {_redact(str(exc), key)}"
        ) from exc
    if resp.status_code != 200:
        logger.warning(
            "dashscope returned %s: %s", resp.status_code, _redact(resp.text, key)[:300]
        )
        raise VisionError(f"dashscope returned {resp.status_code}")
    try:
        data = resp.json()
    except (ValueError, TypeError) as exc:
        raise VisionError("dashscope returned invalid JSON") from exc
    try:
        response_content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise VisionError("dashscope returned malformed payload") from exc
    if isinstance(response_content, list):
        response_content = "\n".join(
            part["text"].strip()
            for part in response_content
            if isinstance(part, dict)
            and part.get("type", "text") == "text"
            and isinstance(part.get("text"), str)
            and part["text"].strip()
        )
    if not isinstance(response_content, str) or not response_content.strip():
        raise VisionError("dashscope returned malformed payload")
    return _redact(response_content.strip(), key)


async def analyze_image_bytes(
    image_bytes: bytes,
    prompt: str = DEFAULT_VISION_PROMPT,
    *,
    mime_type: str = "image/png",
    timeout: float | None = None,
    model: str | None = None,
) -> str:
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise VisionError("image must be non-empty bytes")
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return await analyze_image(
        f"data:{mime_type};base64,{encoded}", prompt, timeout=timeout, model=model
    )


async def analyze_image_safe(
    data_url: str,
    prompt: str = DEFAULT_VISION_PROMPT,
    *,
    timeout: float | None = None,
    model: str | None = None,
) -> dict:
    try:
        insight = await analyze_image(data_url, prompt, timeout=timeout, model=model)
    except Exception as exc:
        return {
            "ok": False,
            "insight": None,
            "error": _redact(str(exc), _configured_key()),
        }
    return {"ok": True, "insight": insight, "error": None}


safe_analyze_image = analyze_image_safe


async def analyze_screenshot(
    image: bytes | str,
    prompt: str = DEFAULT_VISION_PROMPT,
    *,
    timeout: float | None = None,
    model: str | None = None,
) -> str:
    if isinstance(image, str):
        if image.startswith(("data:", "http://", "https://")):
            return await analyze_image(image, prompt, timeout=timeout, model=model)

        from screenshot_client import get_screenshot_image

        try:
            image = await get_screenshot_image(image)
        except UpstreamError as exc:
            raise VisionError(
                _redact(f"could not load screenshot {image}: {exc}", _configured_key())
            ) from exc
    return await analyze_image_bytes(image, prompt, timeout=timeout, model=model)


get_vision_insights = analyze_screenshot


async def analyze_screenshot_safe(
    image: bytes | str,
    prompt: str = DEFAULT_VISION_PROMPT,
    *,
    timeout: float | None = None,
    model: str | None = None,
) -> dict:
    try:
        insight = await analyze_screenshot(image, prompt, timeout=timeout, model=model)
    except Exception as exc:
        return {
            "ok": False,
            "insight": None,
            "error": _redact(str(exc), _configured_key()),
        }
    return {"ok": True, "insight": insight, "error": None}


get_vision_insights_safe = analyze_screenshot_safe
