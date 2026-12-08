"""Shared async LLM helper — one place to call the chat/completions API."""
from __future__ import annotations

import logging

import httpx

from config import settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Raised when the LLM API call fails (non-200 or unparseable reply)."""


async def generate(prompt: str, system: str | None = None) -> str:
    """Call the configured LLM and return the assistant reply text.

    Raises LLMError on a non-200 response or a malformed reply.
    """
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{settings.llm_base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings.llm_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings.llm_model,
                    "messages": messages,
                    "temperature": 0.1,
                },
            )
    except httpx.HTTPError as e:
        raise LLMError(f"LLM request failed: {e}") from e

    if resp.status_code != 200:
        raise LLMError(f"LLM API returned {resp.status_code}: {resp.text[:200]}")

    try:
        result = resp.json()
        return result["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise LLMError(f"LLM API returned an unexpected response: {e}") from e
