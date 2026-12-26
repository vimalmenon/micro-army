"""Daily self-improvement digest: lessons, objectives review, metrics and suggestions.

COM-43 extends the agent lessons digest with a daily self-improvement review for
every enabled agent: it extracts lessons (existing digest), reviews the agent's
objectives, computes performance metrics (success rate and outcome quality), and
suggests improvements to skills/prompts. All work is fail-soft.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from agent_lessons_digest import (
    DEFAULT_DIGEST_LESSONS,
    MAX_DIGEST_OUTCOMES,
    outcome_weight,
    run_lessons_digests,
)
from agent_objectives import ROLE_CATALOG, get_effective_objectives
from agent_outcomes import list_outcomes
from clio_client import put_item
from config import settings

REVIEWS_APP = "agent-self-improvement-reviews"
OBJECTIVE_REVIEW_TIMEOUT = 5.0
MAX_SUGGESTIONS = 5
POSITIVE_SIGNALS = frozenset(
    {"accepted", "correct", "suggestion_verified", "ux_verified", "post_ship_verified"}
)
NEGATIVE_SIGNALS = frozenset({"rejected", "incorrect", "suggestion_not_landed"})

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _field(item: object, name: str, default=None):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def enabled_agents(agents: list[str] | None = None) -> list[str]:
    """Return the agents to process: explicit list, env config, or all roles."""
    if agents is not None:
        if not isinstance(agents, list):
            raise ValueError("agents must be a list")
        names: list[str] = []
        for value in agents:
            key = _strip(value)
            if key and key not in names:
                names.append(key)
        return names
    configured = _strip(getattr(settings, "agent_self_improvement_agents", ""))
    if configured:
        names = []
        for part in configured.split(","):
            key = _strip(part)
            if key and key not in names:
                names.append(key)
        if names:
            return names
    return sorted(ROLE_CATALOG)


def outcome_metrics(outcomes: list) -> dict:
    """Compute success rate and outcome quality for a list of outcomes."""
    positive = 0
    negative = 0
    weights: list[int] = []
    for outcome in outcomes:
        signal = _strip(_field(outcome, "signal")).casefold()
        weight = outcome_weight(outcome)
        weights.append(weight)
        if signal in POSITIVE_SIGNALS:
            positive += 1
        elif signal in NEGATIVE_SIGNALS:
            negative += 1
    total = len(outcomes)
    feedback_total = positive + negative
    return {
        "total_outcomes": total,
        "positive": positive,
        "negative": negative,
        "feedback_total": feedback_total,
        "success_rate": (
            round(positive / feedback_total, 4) if feedback_total else None
        ),
        "verified_outcomes": sum(1 for weight in weights if weight >= 3),
        "outcome_quality": (
            round(sum(weights) / (3 * total), 4) if total else None
        ),
    }


async def review_objectives(agent_id: str) -> dict:
    """Review the agent's effective objectives (fail-soft)."""
    try:
        data = await asyncio.wait_for(
            get_effective_objectives(agent_id),
            timeout=OBJECTIVE_REVIEW_TIMEOUT,
        )
        objectives = [
            _strip(item.get("text"))
            for item in (data.get("objectives") or [])
            if isinstance(item, dict) and _strip(item.get("text"))
        ]
        return {
            "status": "ok",
            "count": len(objectives),
            "objectives": objectives,
            "source": _strip(data.get("source")),
            "stored": bool(data.get("stored")),
            "derived": bool(data.get("derived")),
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 — objective review fails soft
        logger.warning(
            "daily self-improvement objective review failed for %s: %s", agent_id, exc
        )
        return {
            "status": "unavailable",
            "count": 0,
            "objectives": [],
            "source": "",
            "stored": False,
            "derived": False,
            "error": str(exc),
        }


def suggest_improvements(
    agent_id: str,
    metrics: dict,
    objectives_review: dict,
    digest_result: dict,
) -> list[dict]:
    """Suggest prompt/skill/objective improvements from the daily review."""
    suggestions: list[dict] = []
    total = metrics.get("total_outcomes", 0)
    success_rate = metrics.get("success_rate")
    quality = metrics.get("outcome_quality")

    if total == 0:
        suggestions.append(
            {
                "area": "data",
                "suggestion": (
                    "No recent outcomes for this agent; confirm outcome recording is "
                    "wired before tuning prompts."
                ),
            }
        )
    else:
        if success_rate is not None and success_rate < 0.7:
            suggestions.append(
                {
                    "area": "prompt",
                    "suggestion": (
                        "Review rejected outcomes and add explicit guardrails to the "
                        "system prompt; promote the newest lessons into skill guidance."
                    ),
                }
            )
        if quality is not None and quality < 0.5:
            suggestions.append(
                {
                    "area": "skills",
                    "suggestion": (
                        "Require evidence-backed, verified outcomes in skill "
                        "instructions and tighten acceptance checks."
                    ),
                }
            )
        if metrics.get("feedback_total", 0) == 0:
            suggestions.append(
                {
                    "area": "data",
                    "suggestion": (
                        "Capture explicit accepted/rejected feedback on outcomes so "
                        "success rate can be tracked."
                    ),
                }
            )
        elif success_rate is not None and success_rate >= 0.7:
            suggestions.append(
                {
                    "area": "prompt",
                    "suggestion": (
                        "Performance is healthy; keep the current prompt and promote "
                        "verified lessons to shared scope."
                    ),
                }
            )

    if objectives_review.get("status") != "ok" or objectives_review.get("count", 0) == 0:
        suggestions.append(
            {
                "area": "objectives",
                "suggestion": (
                    "Refresh agent objectives from the active profile business intent "
                    "so reviews have clear targets."
                ),
            }
        )
    if digest_result.get("changed"):
        suggestions.append(
            {
                "area": "knowledge",
                "suggestion": (
                    "New lessons were extracted; review them and weave actionable "
                    "entries into the agent prompt/skills."
                ),
            }
        )
    if not suggestions:
        suggestions.append(
            {
                "area": "prompt",
                "suggestion": "No changes suggested; continue monitoring outcomes.",
            }
        )
    return suggestions[:MAX_SUGGESTIONS]


def _digest_summary(digest_result: dict) -> dict:
    return {
        "changed": bool(digest_result.get("changed")),
        "added_count": len(digest_result.get("added") or []),
        "version": digest_result.get("version"),
        "error": digest_result.get("error"),
        "skipped_reason": digest_result.get("skipped_reason"),
    }


def build_agent_review(
    agent_id: str,
    *,
    digest_result: dict,
    outcomes: list,
    objectives_review: dict,
) -> dict:
    """Build one agent's daily self-improvement review."""
    metrics = outcome_metrics(outcomes)
    suggestions = suggest_improvements(
        agent_id, metrics, objectives_review, digest_result
    )
    return {
        "agent_id": agent_id,
        "generated_at": _now(),
        "digest": _digest_summary(digest_result),
        "objectives_review": objectives_review,
        "performance_metrics": metrics,
        "suggestions": suggestions,
    }


async def run_daily_self_improvement(
    agents: list[str] | None = None,
    *,
    max_lessons: int = DEFAULT_DIGEST_LESSONS,
    dry_run: bool = False,
) -> dict:
    """Run the daily self-improvement digest for all configured agents."""
    names = enabled_agents(agents)
    digest_run = await run_lessons_digests(
        names, max_lessons=max_lessons, dry_run=dry_run
    )
    digest_by_agent = {
        _strip(item.get("agent_id")): item
        for item in (digest_run.get("agents") or [])
        if isinstance(item, dict) and _strip(item.get("agent_id"))
    }

    reviews: list[dict] = []
    for name in names:
        digest_result = digest_by_agent.get(
            name, {"agent_id": name, "changed": False, "error": "digest result missing"}
        )
        try:
            outcomes = list(
                await list_outcomes(agent_id=name, limit=MAX_DIGEST_OUTCOMES)
            )
        except Exception as exc:  # noqa: BLE001 — review fails soft
            logger.warning(
                "daily self-improvement outcome read failed for %s: %s", name, exc
            )
            outcomes = []
        objectives_review = await review_objectives(name)
        review = build_agent_review(
            name,
            digest_result=digest_result,
            outcomes=outcomes,
            objectives_review=objectives_review,
        )
        stored = False
        if not dry_run:
            try:
                await put_item(
                    REVIEWS_APP,
                    name,
                    agent_id=name,
                    updated_at=review["generated_at"],
                    digest=review["digest"],
                    objectives_review=review["objectives_review"],
                    performance_metrics=review["performance_metrics"],
                    suggestions=review["suggestions"],
                )
                stored = True
            except Exception as exc:  # noqa: BLE001 — review persistence fails soft
                logger.warning(
                    "daily self-improvement review save failed for %s: %s", name, exc
                )
        reviews.append({**review, "review_stored": stored})

    return {
        "generated_at": _now(),
        "processed": len(reviews),
        "changed": sum(1 for review in reviews if review["digest"]["changed"]),
        "dry_run": dry_run,
        "agents": reviews,
        "error": digest_run.get("error"),
    }
