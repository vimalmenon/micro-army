"""Dedicated Clio conversation documents replacing Hestia's generic chat KV partition."""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

CONVERSATIONS_APP = "rag-conversations"
CONVERSATION_SCHEMA_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _put(item: dict) -> dict:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        raise UpstreamError(f"clio put conversation returned {resp.status_code}")
    return resp.json().get("item", item)


async def _get(conversation_id: str) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{CONVERSATIONS_APP}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            url, params={"id": conversation_id}, headers=correlation_headers()
        )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise UpstreamError(f"clio get conversation returned {resp.status_code}")
    return resp.json().get("item")


async def _scan() -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    payload = {
        "filter_expression": "#app = :app_val",
        "expression_attr_values": {":app_val": CONVERSATIONS_APP},
        "expression_attr_names": {"#app": "app"},
        "limit": 200,
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=payload, headers=correlation_headers())
    if resp.status_code != 200:
        raise UpstreamError(f"clio scan conversations returned {resp.status_code}")
    return resp.json().get("items", [])


async def append_turn(
    question: str,
    answer: str,
    sources: list[dict],
    conversation_id: str | None = None,
) -> dict:
    now = _now()
    conversation_id = conversation_id or uuid.uuid4().hex[:12]
    document = await _get(conversation_id)
    if document is None:
        document = {
            "app": CONVERSATIONS_APP,
            "id": conversation_id,
            "schema_version": CONVERSATION_SCHEMA_VERSION,
            "created_at": now,
            "updated_at": now,
            "turns": [],
        }
    turn = {
        "id": uuid.uuid4().hex[:12],
        "conversation_id": conversation_id,
        "question": question,
        "answer": answer,
        "sources": sources,
        "created_at": now,
    }
    document.setdefault("turns", []).append(turn)
    document["updated_at"] = now
    await _put(document)
    return turn


async def get_conversation(conversation_id: str) -> list[dict]:
    try:
        document = await _get(conversation_id)
    except UpstreamError:
        return []
    turns = list((document or {}).get("turns", []))
    turns.sort(key=lambda turn: turn.get("created_at", ""))
    return turns


async def list_conversations(limit: int = 50) -> list[dict]:
    documents = await _scan()
    summaries = []
    for document in documents:
        turns = document.get("turns", [])
        if not turns:
            continue
        summaries.append(
            {
                "conversation_id": document.get("id", ""),
                "title": turns[0].get("question", "")[:120],
                "turn_count": len(turns),
                "created_at": document.get(
                    "created_at", turns[0].get("created_at", "")
                ),
                "updated_at": document.get(
                    "updated_at", turns[-1].get("created_at", "")
                ),
            }
        )
    summaries.sort(key=lambda item: item["updated_at"], reverse=True)
    return summaries[:limit]


async def list_threads(query: str | None = None) -> list[dict]:
    threads = [turn for document in await _scan() for turn in document.get("turns", [])]
    if query:
        needle = query.casefold()
        threads = [
            turn
            for turn in threads
            if needle in turn.get("question", "").casefold()
            or needle in turn.get("answer", "").casefold()
        ]
    threads.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return [
        {
            "id": turn.get("id", ""),
            "question": turn.get("question", ""),
            "answer": turn.get("answer", ""),
            "sources": turn.get("sources", []),
            "created_at": turn.get("created_at", ""),
        }
        for turn in threads
    ]


async def get_thread(thread_id: str) -> dict | None:
    for document in await _scan():
        for turn in document.get("turns", []):
            if turn.get("id") == thread_id:
                return {
                    "id": turn.get("id", ""),
                    "question": turn.get("question", ""),
                    "answer": turn.get("answer", ""),
                    "sources": turn.get("sources", []),
                    "created_at": turn.get("created_at", ""),
                }
    return None
