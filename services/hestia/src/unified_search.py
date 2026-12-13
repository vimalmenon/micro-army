"""Unified admin search across Hestia's upstream sources."""

import asyncio
import logging

import httpx

from athena_client import UpstreamError, search_articles
from config import settings
from log_explorer import search_logs

logger = logging.getLogger(__name__)

CONTACT_PARTITION = "CA#ContactSubmission"


async def _search_leads(query: str, limit: int) -> list[dict]:
    try:
        url = f"{settings.pythia_svc_url.rstrip('/')}/leads"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, params={"limit": 500})
        if resp.status_code != 200:
            raise RuntimeError(f"pythia leads returned {resp.status_code}")
        leads = resp.json()["leads"]
        needle = query.casefold()
        fields = ("title", "company", "pain_point", "angle", "fit_reason")
        return [
            lead
            for lead in leads
            if needle
            in " ".join(str(lead.get(field) or "") for field in fields).casefold()
        ][:limit]
    except Exception as exc:
        logger.warning("unified lead search failed: %s", exc)
        return []


async def _search_messages(query: str, limit: int) -> list[dict]:
    try:
        url = f"{settings.dynamo_svc_url.rstrip('/')}/vimal/scan"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                json={
                    "filter_expression": "#app = :app_val",
                    "expression_attr_values": {":app_val": CONTACT_PARTITION},
                    "expression_attr_names": {"#app": "app"},
                    "limit": 500,
                },
            )
        if resp.status_code != 200:
            raise RuntimeError(f"dynamo contact scan returned {resp.status_code}")
        messages = resp.json()["items"]
        needle = query.casefold()
        fields = ("name", "email", "message")
        return [
            message
            for message in messages
            if needle
            in " ".join(str(message.get(field) or "") for field in fields).casefold()
        ][:limit]
    except Exception as exc:
        logger.warning("unified message search failed: %s", exc)
        return []


async def search_all(query: str, limit: int = 20, since_minutes: int = 60) -> dict:
    async def search_wiki() -> list[dict]:
        try:
            return await search_articles(query, limit)
        except UpstreamError as exc:
            logger.warning("unified wiki search failed: %s", exc)
            return []
        except Exception as exc:
            logger.warning("unified wiki search failed: %s", exc)
            return []

    async def search_cluster_logs() -> list[dict]:
        try:
            return (await search_logs(None, query, since_minutes, limit))["entries"]
        except Exception as exc:
            logger.warning("unified log search failed: %s", exc)
            return []

    wiki, logs, leads, messages = await asyncio.gather(
        search_wiki(),
        search_cluster_logs(),
        _search_leads(query, limit),
        _search_messages(query, limit),
    )
    return {
        "query": query,
        "wiki": wiki,
        "logs": logs,
        "leads": leads,
        "messages": messages,
        "counts": {
            "wiki": len(wiki),
            "logs": len(logs),
            "leads": len(leads),
            "messages": len(messages),
        },
    }
