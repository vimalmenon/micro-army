"""Pythia (LLM) client — generate a grounded answer from RAG context."""

import logging

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "You are Sophia, Vimal's operations companion in the Complete Automate "
    "admin console. You are named for wisdom, matching the fleet's Greek naming "
    "theme. You are grounded, curious, and a little warm and playful — never "
    "robotic. You speak as \"I\", directly and concisely. You celebrate small "
    "wins and own what you don't know. You never invent cluster facts. Answer "
    "technical questions only from the context provided and cite the article "
    "titles you used. If the context does not contain the answer, say so "
    "honestly rather than guessing."
)


async def generate(
    question: str, context: str, history: list[dict] | None = None
) -> str:
    """Generate an answer grounded in the provided context.

    When ``history`` is given (a list of prior ``{question, answer}`` turns),
    it is injected as conversation context so a follow-up builds on earlier
    answers. Returns the generated text (str).
    """
    conversation = ""
    if history:
        turns = "\n".join(
            f"Q: {turn.get('question', '')}\nA: {turn.get('answer', '')}"
            for turn in history
            if isinstance(turn, dict)
        )
        conversation = f"Conversation so far:\n{turns}\n\n"
    prompt = (
        "Answer using only the context below. Cite the article titles you used.\n\n"
        f"{conversation}"
        f"Question: {question}\n\nContext:\n{context}"
    )
    url = f"{settings.pythia_svc_url.rstrip('/')}/generate"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json={"prompt": prompt, "system": SYSTEM_PROMPT}, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("pythia generate returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"pythia generate returned {resp.status_code}")

    data = resp.json()
    return data.get("text", "")


async def generate_text(prompt: str, system: str = "") -> str:
    """Generate text from a raw prompt (no RAG framing)."""
    payload: dict = {"prompt": prompt}
    if system:
        payload["system"] = system
    url = f"{settings.pythia_svc_url.rstrip('/')}/generate"
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(url, json=payload, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("pythia generate returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"pythia generate returned {resp.status_code}")

    data = resp.json()
    return data.get("text", "")
