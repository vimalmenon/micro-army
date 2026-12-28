"""Clio-backed outcome log for Hestia agents."""

import asyncio
import logging
from collections.abc import Iterable
from datetime import datetime, timezone
from hashlib import sha256
from json import dumps

from agent_metrics import observe_outcome
from agent_outcome_models import AgentOutcome
from athena_client import UpstreamError
from clio_client import get_item_strict, put_item, query_items
from pydantic import ValidationError

from shared.qa_evidence import is_http_url

APP = "agent-outcomes"
AGENT_OUTCOMES_APP = APP
OUTCOMES_APP = APP

logger = logging.getLogger(__name__)


def absolute_links(values: Iterable[object]) -> list[str]:
    valid = (value for value in values if isinstance(value, str) and is_http_url(value))
    return list(dict.fromkeys(valid))


def outcome_id_for(agent_id: str, subject: str, signal: str) -> str:
    """Return the deterministic id for an agent+story(PR/retro)+signal outcome."""
    identity = (agent_id.strip(), subject.strip(), signal.strip())
    return sha256(dumps(identity).encode()).hexdigest()


async def record_outcome(
    agent_id: str,
    source: str,
    signal: str,
    *,
    story_id: str | None = None,
    timestamp: str,
    evidence: str,
    evidence_url: str | None = None,
    evidence_links: Iterable[object] | None = None,
    details: dict | None = None,
    profile: str | None = None,
) -> dict:
    """Record an idempotent outcome keyed by agent, story (or source), and signal."""
    subject = (story_id or "").strip() or source.strip()
    outcome_id = outcome_id_for(agent_id, subject, signal)
    links = absolute_links((evidence_url, *(evidence_links or ())))
    profile = (profile or "").strip() or None
    details = dict(details or {})
    if profile:
        details["profile"] = profile
    outcome = AgentOutcome(
        id=outcome_id,
        agent_id=agent_id,
        source=source,
        signal=signal,
        story_id=story_id,
        timestamp=timestamp,
        evidence=evidence,
        evidence_url=links[0] if links else None,
        evidence_links=links,
        details=details,
        profile=profile,
    )
    existing = await get_item_strict(APP, outcome_id)
    if existing is not None:
        return AgentOutcome.model_validate(
            {**existing, "deduplicated": True}
        ).model_dump()
    await put_item(
        APP, outcome_id, **outcome.model_dump(exclude={"id", "deduplicated"})
    )
    observe_outcome(agent_id, signal)
    return outcome.model_dump()


record_agent_outcome = record_outcome


def _timestamp(outcome: AgentOutcome) -> datetime:
    value = datetime.fromisoformat(outcome.timestamp)
    return value.replace(tzinfo=value.tzinfo or timezone.utc)


async def list_outcomes(
    *, agent_id: str | None = None, signal: str | None = None, limit: int = 50
) -> list[AgentOutcome]:
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    items = await query_items(APP, strict=True)
    try:
        outcomes = [
            AgentOutcome.model_validate(item)
            for item in items
            if (agent_id is None or item.get("agent_id") == agent_id.strip())
            and (signal is None or item.get("signal") == signal.strip())
        ]
    except ValidationError as exc:
        raise UpstreamError("Clio returned an invalid agent outcome") from exc
    outcomes.sort(key=lambda item: item.id)
    outcomes.sort(key=_timestamp, reverse=True)
    return outcomes[:limit]


SIGNAL_ACCEPTED = "accepted"
SIGNAL_REJECTED = "rejected"
SIGNAL_CORRECT = "correct"
SIGNAL_INCORRECT = "incorrect"
FEEDBACK_SIGNALS = (SIGNAL_ACCEPTED, SIGNAL_REJECTED, SIGNAL_CORRECT, SIGNAL_INCORRECT)
FEEDBACK_CAPTURE_TIMEOUT = 2.0


async def record_feedback_outcome(
    agent_id: str,
    source: str,
    signal: str,
    evidence: str = "",
    *,
    profile: str | None = None,
    evidence_url: str | None = None,
    evidence_links: Iterable[object] | None = None,
    details: dict | None = None,
) -> dict | None:
    """Fail-soft capture of an admin feedback verdict into the shared outcome log."""
    if signal not in FEEDBACK_SIGNALS:
        raise ValueError("invalid outcome signal")
    timestamp = datetime.now(timezone.utc).isoformat()
    short_evidence = (
        evidence.strip()[:300]
        if isinstance(evidence, str) and evidence.strip()
        else "admin verdict"
    )
    outcome_details = {"origin": "admin-feedback", **dict(details or {})}
    if profile:
        outcome_details["profile"] = profile
    try:
        return await asyncio.wait_for(
            record_outcome(
                agent_id=agent_id.strip(),
                source=source.strip(),
                signal=signal,
                timestamp=timestamp,
                evidence=short_evidence,
                evidence_url=evidence_url,
                evidence_links=evidence_links,
                details=outcome_details,
                **({"profile": profile} if profile else {}),
            ),
            timeout=FEEDBACK_CAPTURE_TIMEOUT,
        )
    except Exception as exc:
        logger.warning(
            "could not record agent outcome %s/%s/%s: %s",
            agent_id,
            source,
            signal,
            str(exc) or type(exc).__name__,
        )
        return None
