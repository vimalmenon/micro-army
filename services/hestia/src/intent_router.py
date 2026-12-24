"""Natural-language intent classification and dispatch for Sophia."""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

import pythia_client
from agent_lessons import inject_lessons
from athena_client import UpstreamError
from rag_client import answer as rag_answer

logger = logging.getLogger(__name__)

INTENT_AGENT_ID = "intent-router"

_SCOPE_CONTEXT: dict | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def refresh_scope_context(event: dict) -> dict:
    """Refresh cached scope context from a scope-change event (COM-822)."""
    global _SCOPE_CONTEXT
    scope = event.get("scope") if isinstance(event.get("scope"), dict) else {}
    _SCOPE_CONTEXT = {
        "target": "intent_routing",
        "status": "refreshed",
        "event_id": str(event.get("id") or ""),
        "profile": str(event.get("profile") or ""),
        "scope_version": int(event.get("version") or 0),
        "action": str(event.get("action") or ""),
        "scope_text": str(scope.get("scope_text") or ""),
        "in_scope": [str(item) for item in (scope.get("in_scope") or [])],
        "out_of_scope": [str(item) for item in (scope.get("out_of_scope") or [])],
        "refreshed_at": _now(),
    }
    return dict(_SCOPE_CONTEXT)


def get_scope_context() -> dict | None:
    """Return the scope context last refreshed by a scope-change event."""
    return dict(_SCOPE_CONTEXT) if _SCOPE_CONTEXT is not None else None


def clear_scope_context() -> None:
    global _SCOPE_CONTEXT
    _SCOPE_CONTEXT = None


Handler = Callable[[str, list[dict] | None], Awaitable[dict]]

INTENT_CATALOG: list[dict] = [
    {
        "key": "service_status",
        "label": "Service status",
        "description": "Check whether a service is up or down",
        "keywords": [
            "status",
            "up",
            "down",
            "healthy",
            "health",
            "running",
            "degraded",
            "online",
            "offline",
        ],
        "handled": False,
    },
    {
        "key": "service_history",
        "label": "Service history",
        "description": "Uptime and restart history for a service",
        "keywords": ["history", "uptime", "restart", "restarts", "timeline"],
        "handled": False,
    },
    {
        "key": "logs",
        "label": "Log retrieval",
        "description": "Fetch and explain recent service logs",
        "keywords": [
            "log",
            "logs",
            "error",
            "errors",
            "crash",
            "crashed",
            "failed",
            "exception",
            "traceback",
        ],
        "handled": False,
    },
    {
        "key": "portfolio",
        "label": "Portfolio",
        "description": "Stock and precious-metals portfolio value",
        "keywords": [
            "portfolio",
            "stock",
            "stocks",
            "holding",
            "holdings",
            "position",
            "positions",
            "gold",
            "silver",
            "societe",
            "gle",
        ],
        "handled": True,
    },
    {
        "key": "backlog",
        "label": "Backlog",
        "description": "Linear backlog and what's next",
        "keywords": [
            "backlog",
            "story",
            "stories",
            "roadmap",
            "epic",
            "ticket",
            "tickets",
            "whats next",
            "what's next",
        ],
        "handled": False,
    },
    {
        "key": "oracle",
        "label": "Business Oracle",
        "description": "Ask the Business Oracle a decision question",
        "keywords": [
            "oracle",
            "decision",
            "decide",
            "guideline",
            "guidelines",
            "policy",
            "policies",
        ],
        "handled": False,
    },
    {
        "key": "focus",
        "label": "Focus area",
        "description": "The current focus area",
        "keywords": ["focus", "focusing"],
        "handled": False,
    },
    {
        "key": "general",
        "label": "General question",
        "description": "Anything else (wiki Q&A)",
        "keywords": [],
        "handled": False,
    },
]

_HANDLERS: dict[str, Handler] = {}
_INTENT_KEYS = {item["key"] for item in INTENT_CATALOG}


def register_intent_handler(intent: str, handler: Handler) -> None:
    if intent not in _INTENT_KEYS or intent == "general":
        raise ValueError(f"cannot register handler for intent: {intent}")
    _HANDLERS[intent] = handler


def unregister_intent_handler(intent: str) -> None:
    _HANDLERS.pop(intent, None)


def list_intents() -> list[dict]:
    return [{**item, "handled": item["key"] in _HANDLERS} for item in INTENT_CATALOG]


def _keyword_classify(message: str) -> str | None:
    lowered = message.lower()
    best_intent = None
    best_count = 0

    for item in INTENT_CATALOG:
        if item["key"] == "general":
            continue

        count = sum(keyword in lowered for keyword in item["keywords"])
        if count > best_count:
            best_intent = item["key"]
            best_count = count

    return best_intent


def _parse_llm_intent(raw: str) -> str:
    value = raw.strip().strip("`\"'").strip().casefold()
    if value not in _INTENT_KEYS:
        raise ValueError(f"invalid intent: {raw}")
    return value


async def classify_intent(message: str) -> dict:
    keyword_intent = _keyword_classify(message)
    if keyword_intent:
        return {"intent": keyword_intent, "method": "keyword"}

    keys = ", ".join(item["key"] for item in INTENT_CATALOG if item["key"] != "general")
    context = _SCOPE_CONTEXT
    scope_line = (
        f"Active scope profile: {context.get('profile') or 'default'} "
        f"(version {context.get('scope_version') or 0}).\n"
        if context
        else ""
    )
    prompt = (
        f"{scope_line}Classify the message into exactly one intent key. "
        f"Choose one of: {keys}, general. "
        "Reply with exactly one key and no explanation.\n\n"
        f"Message: {message}"
    )

    try:
        system = await inject_lessons(INTENT_AGENT_ID)
        raw = (
            await pythia_client.generate_text(prompt, system=system)
            if system
            else await pythia_client.generate_text(prompt)
        )
        return {"intent": _parse_llm_intent(raw), "method": "llm"}
    except Exception:
        return {"intent": "general", "method": "fallback"}


async def route_message(message: str, history: list[dict] | None = None) -> dict:
    intent = (await classify_intent(message))["intent"]
    handler = _HANDLERS.get(intent)

    if handler:
        result = await handler(message, history)
        return {
            "intent": intent,
            "routed_to": intent,
            "answer": result["answer"],
            "sources": result.get("sources", []),
            "actions": result.get("actions", []),
        }

    result = await rag_answer(message, history=history)
    return {
        "intent": intent,
        "routed_to": "rag",
        "answer": result["answer"],
        "sources": result.get("sources", []),
        "actions": result.get("actions", []),
    }


async def _portfolio_handler(
    message: str,
    history: list[dict] | None = None,
) -> dict:
    from portfolio import get_portfolio

    try:
        result = await get_portfolio()
    except Exception:
        return {
            "answer": "I couldn't fetch the portfolio right now.",
            "sources": [],
            "actions": [],
        }

    lines = [f"Your portfolio is worth {result.total_value}."]
    lines.extend(
        f"- {holding.name or holding.ticker}: {holding.total_value}"
        for holding in result.holdings
    )
    return {"answer": "\n".join(lines), "sources": [], "actions": []}


async def _service_status_handler(
    message: str,
    history: list[dict] | None = None,
) -> dict:
    from service_health import ALL_SERVICES, check_all_services

    logger.info("service status query")
    try:
        statuses = await check_all_services()
    except Exception:
        logger.error("failed to fetch service status", exc_info=True)
        return {
            "answer": "I couldn't fetch service status right now.",
            "sources": [],
            "actions": [],
        }

    lowered = message.lower()
    service_names = [target.name for target in ALL_SERVICES]
    matches = [name for name in service_names if name.lower() in lowered]
    if len(matches) == 1:
        service = next(status for status in statuses if status.name == matches[0])
        lines = [f"{service.name} is {service.status}."]
        if service.version:
            lines.append(f"Deployed version: {service.version}")
        if service.error:
            lines.append(f"Error: {service.error}")
    else:
        up_count = sum(status.status == "up" for status in statuses)
        lines = [f"{up_count} of {len(statuses)} services are up."]
        lines.extend(
            f"- {'✓' if status.status == 'up' else '✗'} {status.name}: "
            f"{status.status}{f' ({status.error})' if status.error else ''}"
            for status in statuses
        )

    return {"answer": "\n".join(lines), "sources": [], "actions": []}


if "portfolio" not in _HANDLERS:
    register_intent_handler("portfolio", _portfolio_handler)

if "service_status" not in _HANDLERS:
    register_intent_handler("service_status", _service_status_handler)
