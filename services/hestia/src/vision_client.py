import logging

import httpx

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)


async def analyze_image(data_url: str, prompt: str) -> str:
    url = f"{settings.dashscope_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": settings.dashscope_vision_model,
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
        "Authorization": f"Bearer {settings.dashscope_api_key}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(url, json=payload, headers=headers)

    if resp.status_code != 200:
        logger.error("dashscope returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"dashscope returned {resp.status_code}")

    data = resp.json()
    return data["choices"][0]["message"]["content"]
