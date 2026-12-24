"""Client for the rag-orchestrator service."""

from urllib.parse import quote

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers


async def _request(
    method: str, path: str, allow_404: bool = False, **kwargs
) -> httpx.Response:
    if not settings.rag_orchestrator_enabled:
        raise UpstreamError("rag-orchestrator disabled by feature flag")
    url = f"{settings.rag_svc_url.rstrip('/')}{path}"
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.request(
            method, url, headers=correlation_headers(), **kwargs
        )
    if response.status_code != 200 and not (allow_404 and response.status_code == 404):
        operation = path.rsplit("/", 1)[-1]
        raise UpstreamError(
            f"rag-orchestrator {operation} returned {response.status_code}"
        )
    return response


async def answer(question: str, history: list[dict] | None = None) -> dict:
    """Cut over to rag-orchestrator's canonical POST /query endpoint (COM-811)."""
    return await query(question, history=history)


async def query(question: str, history: list[dict] | None = None) -> dict:
    """Canonical RAG query against rag-orchestrator's POST /query (COM-811)."""
    response = await _request(
        "POST", "/query", json={"question": question, "history": history or []}
    )
    return response.json()


async def ask(payload: dict) -> dict:
    return (await _request("POST", "/rag/ask", json=payload)).json()


async def ask_logs(question: str) -> dict:
    return (await _request("POST", "/rag/ask-logs", json={"question": question})).json()


async def list_threads(q: str | None = None) -> list[dict]:
    kwargs = {"params": {"q": q}} if q else {}
    return (
        (await _request("GET", "/rag/ask/threads", **kwargs)).json().get("threads", [])
    )


async def get_thread(thread_id: str) -> dict | None:
    response = await _request(
        "GET", f"/rag/ask/threads/{quote(thread_id, safe='')}", allow_404=True
    )
    return response.json().get("thread")


async def list_conversations() -> list[dict]:
    return (
        (await _request("GET", "/rag/ask/conversations"))
        .json()
        .get("conversations", [])
    )


async def get_conversation(conversation_id: str) -> list[dict]:
    response = await _request(
        "GET",
        f"/rag/ask/conversations/{quote(conversation_id, safe='')}",
        allow_404=True,
    )
    return response.json().get("turns", [])


async def append_turn(
    question: str,
    answer: str,
    sources: list[dict],
    conversation_id: str | None = None,
) -> dict:
    response = await _request(
        "POST",
        "/rag/conversations/turns",
        json={
            "question": question,
            "answer": answer,
            "sources": sources,
            "conversation_id": conversation_id,
        },
    )
    return response.json().get("turn", {})


async def generate_text(prompt: str, system: str = "") -> str:
    response = await _request(
        "POST", "/rag/generate-text", json={"prompt": prompt, "system": system}
    )
    return response.json().get("text", "")


async def generate(
    question: str, context: str, history: list[dict] | None = None
) -> str:
    response = await _request(
        "POST",
        "/rag/generate",
        json={"question": question, "context": context, "history": history or []},
    )
    return response.json().get("text", "")
