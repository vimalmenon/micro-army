"""Clio-backed verdicts from Hestia agent feedback."""

import asyncio
import hashlib
import logging
from datetime import datetime, timezone

from clio_client import get_item_strict as get_item
from clio_client import put_item, query_items

AGENT_OUTCOMES_APP = "agent-outcomes"
SIGNAL_ACCEPTED = "accepted"
SIGNAL_REJECTED = "rejected"
SIGNAL_CORRECT = "correct"
SIGNAL_INCORRECT = "incorrect"
SIGNALS = (SIGNAL_ACCEPTED, SIGNAL_REJECTED, SIGNAL_CORRECT, SIGNAL_INCORRECT)
MAX_EVIDENCE_CHARS = 300
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
CAPTURE_TIMEOUT = 2.0

logger = logging.getLogger(__name__)


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_agent_id(agent_id: str) -> str:
    key = _strip(agent_id)
    if not key:
        raise ValueError("agent_id is required")
    return key


def _coerce_outcomes(doc: object) -> list[dict]:
    entries = doc.get("outcomes") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        return []

    outcomes = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        outcome = {
            field: _strip(entry.get(field))
            for field in ("id", "agent_id", "source", "signal", "timestamp")
        }
        if all(outcome.values()) and outcome["signal"] in SIGNALS:
            evidence = entry.get("evidence")
            outcome["evidence"] = (
                evidence[:MAX_EVIDENCE_CHARS] if isinstance(evidence, str) else ""
            )
            outcomes.append(outcome)
    return outcomes


async def record_outcome(
    agent_id: str, source: str, signal: str, evidence: str = ""
) -> dict | None:
    key = _normalize_agent_id(agent_id)
    source = _strip(source)
    signal = _strip(signal)
    if not source:
        raise ValueError("source is required")
    if signal not in SIGNALS:
        raise ValueError("invalid outcome signal")

    digest = hashlib.sha256(f"{key}|{source}|{signal}".encode()).hexdigest()
    outcome_id = f"out_{digest[:16]}"
    try:
        async with asyncio.timeout(CAPTURE_TIMEOUT):
            outcomes = _coerce_outcomes(await get_item(AGENT_OUTCOMES_APP, key))
            for outcome in outcomes:
                if outcome["id"] == outcome_id:
                    return outcome

            now = datetime.now(timezone.utc).isoformat()
            outcome = {
                "id": outcome_id,
                "agent_id": key,
                "source": source,
                "signal": signal,
                "timestamp": now,
                "evidence": _strip(evidence)[:MAX_EVIDENCE_CHARS],
            }
            # shortcut: whole-document writes can race; use conditional updates for concurrent writers.
            await put_item(
                AGENT_OUTCOMES_APP,
                key,
                agent_id=key,
                outcomes=[*outcomes, outcome],
                updated_at=now,
            )
            return outcome
    except Exception as exc:
        logger.warning(
            "could not record agent outcome %s/%s/%s: %s",
            key,
            source,
            signal,
            str(exc) or type(exc).__name__,
        )
        return None


async def list_outcomes(
    agent_id: str | None = None, limit: int = DEFAULT_LIST_LIMIT
) -> list[dict]:
    if agent_id is None:
        docs = await query_items(AGENT_OUTCOMES_APP, strict=True)
        outcomes = [outcome for doc in docs for outcome in _coerce_outcomes(doc)]
    else:
        key = _normalize_agent_id(agent_id)
        outcomes = _coerce_outcomes(await get_item(AGENT_OUTCOMES_APP, key))
    outcomes.sort(key=lambda outcome: outcome["timestamp"], reverse=True)
    return outcomes[: max(1, min(MAX_LIST_LIMIT, limit))]
