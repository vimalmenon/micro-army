"""Daily self-improvement digest: lessons, objectives review, metrics and suggestions.

COM-43 extends the agent lessons digest with a daily self-improvement review for
every enabled agent: it extracts lessons (existing digest), reviews the agent's
objectives, computes performance metrics (success rate and outcome quality), and
suggests improvements to skills/prompts. All work is fail-soft.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

import llm_config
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
from llm_config_models import LLMConfigTestRequest

REVIEWS_APP = "agent-self-improvement-reviews"
OBJECTIVE_REVIEW_TIMEOUT = 5.0
MAX_SUGGESTIONS = 5
LLM_REQUEST_TIMEOUT = 20.0
POSITIVE_SIGNALS = frozenset(
    {"accepted", "correct", "suggestion_verified", "ux_verified", "post_ship_verified"}
)
NEGATIVE_SIGNALS = frozenset({"rejected", "incorrect", "suggestion_not_landed"})
LLM_SYSTEM_PROMPT = (
    "You review an autonomous agent's recent performance and suggest concise, "
    "actionable improvements to its prompts, skills, objectives, or data "
    "collection. Return ONLY a JSON array of objects with keys 'area' and "
    "'suggestion'. Use areas: prompt, skills, objectives, data, knowledge. "
    f"Return at most {MAX_SUGGESTIONS} suggestions."
)

logger = logging.getLogger(__name__)


async def get_effective_config(agent_id: str):
    """Load an agent's effective LLM config from Hestia's LLM config API layer."""
    return await llm_config.get_effective_config(agent_id)


async def get_agent_config(agent_id: str):
    """Load an agent-specific LLM override."""
    return await llm_config.get_agent_config(agent_id)


async def get_global_default():
    """Load the global default LLM config."""
    return await llm_config.get_global_default()


def _normalize_llm_config(config: object, agent_id: str) -> dict | None:
    if config is None:
        return None
    if hasattr(config, "model_dump"):
        data = config.model_dump()
    elif isinstance(config, dict):
        data = dict(config)
    else:
        data = {
            "id": getattr(config, "id", None),
            "provider": getattr(config, "provider", None),
            "model": getattr(config, "model", None),
            "api_key_ref": getattr(config, "api_key_ref", None),
            "agent_id": getattr(config, "agent_id", None),
        }
    provider = data.get("provider")
    provider = getattr(provider, "value", provider)
    owner_agent = data.get("agent_id")
    source = "agent" if owner_agent == agent_id else "global"
    return {
        "id": data.get("id"),
        "provider": provider,
        "model": data.get("model"),
        "api_key_ref": data.get("api_key_ref"),
        "agent_id": owner_agent,
        "source": source,
        "inherited": source == "global",
    }


async def resolve_agent_llm_config(agent_id: str) -> dict | None:
    """Resolve an agent's LLM config: agent override, then global default.

    Loads from Hestia's LLM config API layer and fails soft to ``None`` when no
    configuration is available.
    """
    config = None
    try:
        config = await get_effective_config(agent_id)
    except Exception as exc:  # noqa: BLE001 — config lookup fails soft
        logger.warning("LLM config lookup failed for %s: %s", agent_id, exc)
    if config is None:
        try:
            config = await get_agent_config(agent_id)
        except Exception as exc:  # noqa: BLE001 — config lookup fails soft
            logger.warning("agent LLM config lookup failed for %s: %s", agent_id, exc)
    if config is None:
        try:
            config = await get_global_default()
        except Exception as exc:  # noqa: BLE001 — config lookup fails soft
            logger.warning("global LLM config lookup failed: %s", exc)
    return _normalize_llm_config(config, agent_id)


def _resolve_api_key(request: LLMConfigTestRequest) -> str | None:
    return llm_config._resolve_api_key(request)


def _provider_chat_url(provider) -> str:
    return llm_config._provider_chat_url(provider)


async def _send_chat_completion(url: str, headers: dict, payload: dict, timeout: float):
    return await llm_config._send_chat_completion(url, headers, payload, timeout)


def _parse_llm_suggestions(raw: object) -> list[dict]:
    if not isinstance(raw, str):
        return []
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    suggestions: list[dict] = []
    valid_areas = {"prompt", "skills", "objectives", "data", "knowledge"}
    for item in parsed:
        if not isinstance(item, dict):
            continue
        suggestion = _strip(item.get("suggestion") or item.get("text"))
        if not suggestion:
            continue
        area = _strip(item.get("area")).casefold() or "prompt"
        if area not in valid_areas:
            area = "prompt"
        suggestions.append({"area": area, "suggestion": suggestion})
        if len(suggestions) >= MAX_SUGGESTIONS:
            break
    return suggestions


async def generate_llm_suggestions(
    agent_id: str,
    metrics: dict,
    objectives_review: dict,
    digest_result: dict,
    llm_config_dict: dict | None,
) -> list[dict] | None:
    """Ask the agent's configured LLM provider for improvement suggestions.

    Returns ``None`` when no config/key is available or the call fails, so the
    daily digest can fall back to the deterministic rule-based suggestions.
    """
    if not llm_config_dict:
        return None
    provider = llm_config_dict.get("provider")
    model = llm_config_dict.get("model")
    if not provider or not model:
        return None
    api_key_ref = _strip(llm_config_dict.get("api_key_ref")) or None
    try:
        request = LLMConfigTestRequest(
            provider=provider,
            model=model,
            api_key_ref=api_key_ref,
        )
    except Exception as exc:  # noqa: BLE001 — invalid config fails soft
        logger.warning("invalid LLM config for %s: %s", agent_id, exc)
        return None
    api_key = _resolve_api_key(request)
    if not api_key:
        return None

    prompt = (
        f"Agent: {agent_id}\n"
        f"Performance metrics (JSON): {json.dumps(metrics | {'agent_id': agent_id}, default=str)}\n"
        f"Objectives review (JSON): {json.dumps(objectives_review, default=str)}\n"
        f"Digest summary (JSON): {json.dumps(_digest_summary(digest_result), default=str)}\n"
        "Suggest up to "
        f"{MAX_SUGGESTIONS} improvements as a JSON array of {{'area', 'suggestion'}}."
    )
    payload = {
        "model": request.model,
        "messages": [
            {"role": "system", "content": LLM_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "stream": False,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    try:
        url = _provider_chat_url(request.provider)
        response = await _send_chat_completion(
            url, headers, payload, LLM_REQUEST_TIMEOUT
        )
    except Exception as exc:  # noqa: BLE001 — LLM call fails soft
        logger.warning("LLM suggestions failed for %s: %s", agent_id, exc)
        return None
    status = getattr(response, "status_code", 0)
    if not 200 <= status < 300:
        logger.warning("LLM suggestions for %s returned %s", agent_id, status)
        return None
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        logger.warning("LLM suggestions for %s returned malformed payload: %s", agent_id, exc)
        return None
    suggestions = _parse_llm_suggestions(content)
    return suggestions or None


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
    llm_config: dict | None = None,
    suggestions: list[dict] | None = None,
    metrics: dict | None = None,
) -> dict:
    """Build one agent's daily self-improvement review."""
    if metrics is None:
        metrics = outcome_metrics(outcomes)
    if suggestions is None:
        suggestions = suggest_improvements(
            agent_id, metrics, objectives_review, digest_result
        )
    review = {
        "agent_id": agent_id,
        "generated_at": _now(),
        "llm_config": llm_config,
        "digest": _digest_summary(digest_result),
        "objectives_review": objectives_review,
        "performance_metrics": metrics,
        "suggestions": suggestions,
    }
    if llm_config:
        review["llm_config"] = llm_config
    return review


async def run_daily_self_improvement(
    agents: list[str] | None = None,
    *,
    max_lessons: int = DEFAULT_DIGEST_LESSONS,
    dry_run: bool = False,
) -> dict:
    """Run the daily self-improvement digest for all configured agents."""
    from llm_resolver import resolve_llm_config
    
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
        metrics = outcome_metrics(outcomes)
        
        # Resolve LLM config for this agent
        try:
            from llm_resolver import resolve_llm_config
            llm_resolved = await resolve_llm_config(name)
            llm_config = {
                "provider": llm_resolved.provider,
                "model": llm_resolved.model,
                "source": llm_resolved.source,
            }
        except Exception as exc:
            logger.warning("Failed to resolve LLM config for %s: %s", name, exc)
            llm_config = None
        
        llm_suggestions = None
        if llm_config:
            llm_suggestions = await generate_llm_suggestions(
                name, metrics, objectives_review, digest_result, llm_config
            )
        
        review = build_agent_review(
            name,
            digest_result=digest_result,
            outcomes=outcomes,
            objectives_review=objectives_review,
            llm_config=llm_config,
            suggestions=llm_suggestions,
            metrics=metrics,
        )
        stored = False
        if not dry_run:
            try:
                await put_item(
                    REVIEWS_APP,
                    name,
                    agent_id=name,
                    updated_at=review["generated_at"],
                    llm_config=review["llm_config"],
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
