import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone

import httpx
import profile_guardrails
import scope_profiles
from agent_lessons import inject_active_lessons, inject_lessons
from agent_outcomes import SIGNAL_CORRECT, SIGNAL_INCORRECT
from agent_outcomes import record_feedback_outcome as record_outcome
from athena_client import UpstreamError
from clio_client import get_item, put_item, query_items
from config import settings
from fail_soft import fail_soft_call
from feature_classifier import rollup_story_features
from focus_areas import derive_focus_areas, get_active_focus_area, list_focus_areas
from issue_client import get_backlog
from oracle_parameters import (
    MAX_PARAMETERS,
    PARAMETERS_APP,
    SCOPE_PARAMETER_KEYS,
    SEEDED_TUNABLE_KEYS,
    delete_parameter,
    get_parameters,
    render_parameters_block,
    set_parameter,
    validate_parameter_proposal,
)
from oracle_scope import get_scope_text
from pythia_client import generate_text
from scope_audit import record_parameter_review
from scope_profiles import (
    UnknownScopeProfileError,
    get_active_profile,
    record_active_profile_usage,
)
from story_states import normalize_state

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

ORACLE_AGENT_ID = "oracle"
GUIDELINES_APP = "oracle-guidelines"
DECISIONS_APP = "oracle-decisions"
PROPOSALS_APP = "oracle-proposals"
REVIEWS_APP = "oracle-parameter-reviews"
REVIEW_FINGERPRINT_ID = "latest"
REVIEW_DECISION_WINDOW = 20
ORACLE_FOCUS_APP = "oracle-focus"
ORACLE_FOCUS_ID = "current"
QUESTIONS_APP = "oracle-questions"
KNOWLEDGE_APP = "oracle-knowledge"
KNOWLEDGE_ID = "current"
DIGEST_STATE_APP = "oracle-digest-state"
DIGEST_STATE_ID = "current"
COMPLETED_WINDOW_HOURS = 24
ORACLE_WIKI_MAX_CHARS = 50000
ORACLE_WIKI_HEAD_CHARS = 2000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _recently_completed(
    backlog: list[dict], window_hours: int = COMPLETED_WINDOW_HOURS
) -> list[dict]:
    now = datetime.now(timezone.utc)
    recent = [
        story
        for story in backlog
        if normalize_state(story.get("state")) == "Done"
        and (completed_at := _parse_iso(story.get("completed_at")))
        and (now - completed_at).total_seconds() <= window_hours * 3600
    ]
    return sorted(
        recent,
        key=lambda story: (
            story.get("completed_at") or "",
            story.get("identifier") or "",
        ),
    )


def _progress_context(rollup: dict, recently_completed: list[dict]) -> str:
    lines = ["Feature progress (done/total):"]
    lines.extend(
        f"- {feature.get('feature', '')}: {feature.get('done', 0)}/"
        f"{feature.get('total', 0)} done "
        f"({feature.get('total', 0) - feature.get('done', 0)} pending)"
        for feature in rollup.get("features", [])
    )
    lines.extend(["", "Recently completed (last 24h):"])
    lines.extend(
        f"- {story.get('identifier', '')} {story.get('title', '')}"
        for story in recently_completed
    )
    if not recently_completed:
        lines.append("(none)")
    return "\n".join(lines)


def _without_app(item: dict) -> dict:
    return {key: value for key, value in item.items() if key != "app"}


async def list_guidelines() -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json={
                "filter_expression": "app = :app",
                "expression_attr_values": {":app": GUIDELINES_APP},
            },
            headers=correlation_headers(),
        )

    if response.status_code != 200:
        logger.error(
            "clio scan guidelines returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio scan guidelines returned {response.status_code}")

    items = response.json().get("items", [])
    items = [_without_app(item) for item in items]
    items.sort(key=lambda item: (item.get("priority", 3), item.get("title", "")))
    return items


async def get_guideline(guideline_id: str) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{GUIDELINES_APP}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"id": guideline_id},
            headers=correlation_headers(),
        )

    if response.status_code == 404:
        return None
    if response.status_code != 200:
        logger.error(
            "clio get guideline returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio get guideline returned {response.status_code}")

    item = response.json().get("item")
    return _without_app(item) if item else None


async def upsert_guideline(body: dict) -> dict:
    guideline_id = body.get("id")
    existing = await get_guideline(guideline_id) if guideline_id else None
    now = _now()

    item = {
        "app": GUIDELINES_APP,
        "id": guideline_id or f"gl-{uuid.uuid4().hex[:12]}",
        "title": body["title"],
        "content": body["content"],
        "category": body.get("category", "general"),
        "priority": body.get("priority", 3),
        "tags": body.get("tags", []),
        "created_at": existing.get("created_at", now) if existing else now,
        "updated_at": now,
    }

    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json=item,
            headers=correlation_headers(),
        )

    if response.status_code != 200:
        logger.error(
            "clio put guideline returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio put guideline returned {response.status_code}")

    saved = response.json().get("item", item)
    return _without_app(saved)


async def delete_guideline(guideline_id: str) -> bool:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{GUIDELINES_APP}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.delete(
            url,
            params={"id": guideline_id},
            headers=correlation_headers(),
        )

    if response.status_code == 404:
        return False
    if response.status_code != 200:
        logger.error(
            "clio delete guideline returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio delete guideline returned {response.status_code}")
    return True


async def _with_read_timeout_retry(call, *args, **kwargs):
    for attempt in range(2):
        try:
            return await call(*args, **kwargs)
        except httpx.ReadTimeout:
            if attempt == 1:
                raise
            logger.warning("oracle: ReadTimeout; retrying once")


def _trim_oracle_wiki_content(content: str) -> str:
    if len(content) <= ORACLE_WIKI_MAX_CHARS:
        return content
    head = content[:ORACLE_WIKI_HEAD_CHARS]
    tail = content[-(ORACLE_WIKI_MAX_CHARS - ORACLE_WIKI_HEAD_CHARS) :]
    idx = tail.find("\n### ")
    if idx != -1:
        tail = tail[idx + 1 :]
    return f"{head.rstrip()}\n\n<!-- older decisions trimmed -->\n\n{tail}"


async def _append_decision_to_wiki(decision: dict) -> None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/wiki"
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(
            url,
            params={"id": "oracle"},
            headers=correlation_headers(),
        )

        if response.status_code == 404:
            return
        if response.status_code != 200:
            logger.error(
                "clio get oracle wiki returned %s: %s",
                response.status_code,
                response.text[:300],
            )
            raise UpstreamError(f"clio get oracle wiki returned {response.status_code}")

        wiki_item = response.json().get("item")
        if not wiki_item:
            return

        block = (
            f"### {decision['created_at']} — {decision['question']}\n"
            f"- Decision: {decision['decision']}\n"
            f"- Clarifying question: {decision['clarifying_question']}\n"
            f"- Rationale: {decision['rationale']}\n"
            f"- Guidelines used: {', '.join(decision['guidelines_used'])}"
        )
        content = f"{wiki_item.get('content', '')}\n\n{block}"
        wiki_item["content"] = _trim_oracle_wiki_content(content)
        wiki_item["updated_at"] = _now()

        save_response = await client.post(
            f"{settings.clio_svc_url.rstrip('/')}/vimal/item",
            json=wiki_item,
            headers=correlation_headers(),
        )

    if save_response.status_code != 200:
        logger.error(
            "clio put oracle wiki returned %s: %s",
            save_response.status_code,
            save_response.text[:300],
        )
        raise UpstreamError(
            f"clio put oracle wiki returned {save_response.status_code}"
        )


async def _oracle_profile_context(profile: str | None) -> dict:
    """Resolve the active or explicitly requested scope profile for one query."""
    if profile is not None:
        requested = profile.strip()
        if not requested:
            raise UnknownScopeProfileError("profile name is required")
        return await scope_profiles.get_profile_focus(requested)
    try:
        context = await scope_profiles.get_active_profile_focus()
    except Exception as exc:  # noqa: BLE001 — fall back to admin when unavailable
        logger.warning("oracle: active profile context failed: %s", exc)
        context = {}
    if not context.get("exists"):
        return {
            "profile": "admin",
            "exists": False,
            "label": "",
            "scope_text": "",
            "in_scope": [],
            "out_of_scope": [],
            "focus": None,
            "focus_feature": None,
        }
    return context


async def query_oracle(question: str, profile: str | None = None) -> dict:
    context = await _oracle_profile_context(profile)
    resolved_profile = context.get("profile") or "admin"
    try:
        await record_active_profile_usage("oracle_query")
    except Exception as exc:  # noqa: BLE001  telemetry is best-effort
        logger.error("oracle: scope profile usage recording failed: %s", exc)

    guidelines = await list_guidelines()

    if not guidelines:
        decision_text = "No guidelines configured yet."
        rationale = "Add guidelines before asking the Oracle."
        clarifying_question = ""
        guideline_ids: list[str] = []
    else:
        guideline_context = "\n".join(
            f"[{guideline.get('id')}] {guideline.get('title', '')} — "
            f"{guideline.get('content', '')}"
            for guideline in guidelines
        )
        scope_text = ""
        use_profile_scope = profile is not None or context.get("exists")
        for args in ((resolved_profile,), ()) if use_profile_scope else ((),):
            try:
                scope_text = (await get_scope_text(*args) or "").strip()
            except Exception as exc:
                logger.warning(
                    "oracle: scope read failed for %s: %s",
                    args[0] if args else "global",
                    exc,
                )
            if scope_text:
                break
        scope_text = scope_text or (context.get("scope_text") or "").strip()

        focus = ""
        try:
            catalog = await list_focus_areas(profile=resolved_profile)
            focus = (catalog.get("active") or "").strip() or next(
                (
                    entry.strip()
                    for entry in catalog.get("focuses") or []
                    if entry.strip()
                ),
                "",
            )
        except Exception as exc:
            logger.warning(
                "oracle: focus read failed for %r: %s", resolved_profile, exc
            )
        focus = focus or (context.get("focus") or "").strip()
        focus_line = (
            f" The current Oracle focus for profile {resolved_profile} is: {focus}."
            if focus
            else ""
        )
        knowledge_context = await get_knowledge_context()
        knowledge_block = (
            "\n\nRecent Oracle knowledge (digests/notes — may provide background):\n"
            f"{knowledge_context}"
            if knowledge_context
            else ""
        )
        system = (
            "You are the Business Oracle for Complete Automate, supporting Vimal "
            f"Menon. Your scope is: {scope_text}."
            f"{focus_line} "
            "You make decisions grounded ONLY in the "
            "provided guidelines. If the question is outside this scope, flag it "
            "as out of scope and defer rather than "
            "deciding. If the guidelines do not cover the question, say so and "
            "recommend adding a guideline."
        )
        parameters = await get_parameters()
        if use_profile_scope:
            # The synthesized scope parameters come from the global document.
            parameters = [
                (
                    {**parameter, "value": scope_text}
                    if parameter["key"] == "scope_text"
                    else parameter
                )
                for parameter in parameters
                if parameter["key"] not in ("in_scope", "out_of_scope")
            ]
        parameters_block = (
            f"\n\n{render_parameters_block(parameters)}" if parameters else ""
        )
        prompt = (
            "Answer the following business question using only the guidelines below. "
            "Return STRICT JSON with exactly these keys: "
            '"decision" (string), "rationale" (string), '
            '"guideline_ids" (list of guideline ids relied upon), and '
            '"clarifying_question" (string). '
            "If the question is ambiguous, incomplete, or not covered by the guidelines, "
            'set "decision" to an empty string and include a "clarifying_question" '
            "(a specific question to disambiguate). Otherwise set "
            '"clarifying_question" to an empty string. '
            "Do not wrap the JSON in markdown.\n\n"
            f"Profile scope ({resolved_profile}): {scope_text}\n\n"
            f"Question: {question}\n\n"
            f"Guidelines:\n{guideline_context}"
            f"{knowledge_block}"
            f"{parameters_block}"
        )
        system = await inject_active_lessons(ORACLE_AGENT_ID, system)
        raw_text = await _with_read_timeout_retry(generate_text, prompt, system)
        cleaned_text = raw_text.strip()

        if cleaned_text.startswith("```"):
            lines = cleaned_text.splitlines()
            if lines and lines[0].strip().startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned_text = "\n".join(lines).strip()

        try:
            parsed = json.loads(cleaned_text)
            if not isinstance(parsed, dict):
                raise ValueError("oracle response was not a JSON object")
            decision_text = str(parsed.get("decision", ""))
            rationale = str(parsed.get("rationale", ""))
            clarifying_question = str(parsed.get("clarifying_question", ""))
            raw_guideline_ids = parsed.get("guideline_ids", [])
            guideline_ids = (
                [str(value) for value in raw_guideline_ids]
                if isinstance(raw_guideline_ids, list)
                else []
            )
        except (json.JSONDecodeError, TypeError, ValueError):
            decision_text = raw_text
            rationale = ""
            clarifying_question = ""
            guideline_ids = []

    decision = {
        "id": f"dc-{uuid.uuid4().hex[:12]}",
        "profile": resolved_profile,
        "question": question,
        "decision": decision_text,
        "rationale": rationale,
        "clarifying_question": clarifying_question,
        "guidelines_used": guideline_ids,
        "correct": None,
        "created_at": _now(),
    }
    await _with_read_timeout_retry(_append_decision_to_wiki, decision)
    await profile_guardrails.capture_agent_run("oracle", "")
    return decision


async def list_decisions() -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json={
                "filter_expression": "app = :app",
                "expression_attr_values": {":app": DECISIONS_APP},
            },
            headers=correlation_headers(),
        )

    if response.status_code != 200:
        logger.error(
            "clio scan decisions returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio scan decisions returned {response.status_code}")

    items = response.json().get("items", [])
    items = [_without_app(item) for item in items]
    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return items


async def flag_decision(
    decision_id: str,
    correct: bool,
    note: str = "",
) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{DECISIONS_APP}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"id": decision_id},
            headers=correlation_headers(),
        )

    if response.status_code == 404:
        return None
    if response.status_code != 200:
        logger.error(
            "clio get decision returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio get decision returned {response.status_code}")

    stored = response.json().get("item")
    if not stored:
        return None

    stored["correct"] = correct
    if note:
        stored.setdefault("feedback_notes", []).append(note)

    put_url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        put_response = await client.post(
            put_url,
            json=stored,
            headers=correlation_headers(),
        )

    if put_response.status_code != 200:
        logger.error(
            "clio put decision feedback returned %s: %s",
            put_response.status_code,
            put_response.text[:300],
        )
        raise UpstreamError(
            f"clio put decision feedback returned {put_response.status_code}"
        )

    updated = put_response.json().get("item", stored)
    await fail_soft_call(
        record_outcome,
        "oracle",
        decision_id,
        SIGNAL_CORRECT if correct else SIGNAL_INCORRECT,
        note.strip() or stored.get("question") or stored.get("title") or "",
        message=f"could not record agent outcome for {decision_id}",
        level=logging.WARNING,
    )
    return _without_app(updated)


async def propose_improvements() -> list[dict]:
    parameters = await get_parameters()
    guidelines = await list_guidelines()
    decisions = await list_decisions()

    parameter_context = "\n".join(
        f"- {parameter.get('key', '')}: {parameter.get('value', '')} "
        f"({parameter.get('description', '')}) "
        f"[kind={parameter.get('kind', 'tunable')}, "
        f"read_only={parameter.get('read_only', False)}]"
        for parameter in parameters
    )
    existing_tunable_keys = {
        parameter["key"] for parameter in parameters if not parameter.get("read_only")
    }

    guideline_context = "\n".join(
        f"[{guideline.get('id')}] {guideline.get('title', '')} — "
        f"{guideline.get('content', '')}"
        for guideline in guidelines
    )
    decision_context = "\n".join(
        f"Question: {decision.get('question', '')}\n"
        f"Decision: {decision.get('decision', '')}"
        + (
            f"\nCorrect: {decision.get('correct')}"
            if decision.get("correct") is not None
            else ""
        )
        for decision in decisions
    )
    scope_text = await get_scope_text()
    knowledge_context = await get_knowledge_context()
    system = (
        "You are the Business Oracle for Complete Automate, supporting Vimal Menon. "
        "You continuously improve your own operating guidelines. Your scope is: "
        f"{scope_text} propose only guidelines and parameters within that scope. "
        "Return only a STRICT JSON array with at most 3-5 proposals per review."
    )
    prompt = (
        "Review the current guidelines, parameters, and recent decisions below. "
        "Identify useful improvements to the Oracle's operating guidelines and "
        "runtime parameters. Return a STRICT JSON array of improvement proposals. "
        "Each proposal must be one of these shapes: "
        '{"type":"new_guideline","title":str,"content":str,"category":str,'
        '"priority":int}; '
        '{"type":"new_parameter","key":str,"label":str,"value":str,'
        '"description":str,"category":str,"priority":int,"kind":str,'
        '"check":str,"payoff":str}; or '
        '{"type":"update_parameter","key":str,"label":str,"value":str,'
        '"description":str,"category":str,"priority":int,"kind":str,'
        '"check":str,"payoff":str}. '
        'Priority must be between 1 and 5. Kind must be one of "scope" or '
        '"tunable" and defaults to "tunable". Check must be a testable '
        'Check: clause, such as "Check: parameter X is present in the rendered '
        'parameters block". Payoff must be one line describing the value to the '
        "admin. For new parameters, do not propose existing keys. "
        "Do not wrap the response in markdown.\n\n"
        f"Current guidelines:\n{guideline_context}\n\n"
        f"Current parameters:\n{parameter_context}\n\n"
        f"Recent decisions:\n{decision_context}"
        + (
            f"\n\nRecent Oracle knowledge (digests/notes):\n{knowledge_context}"
            if knowledge_context
            else ""
        )
    )

    system = await inject_active_lessons(ORACLE_AGENT_ID, system)
    raw_text = await generate_text(prompt, system)
    cleaned_text = raw_text.strip()

    if cleaned_text.startswith("```"):
        lines = cleaned_text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned_text = "\n".join(lines).strip()

    try:
        parsed = json.loads(cleaned_text)
    except (json.JSONDecodeError, TypeError):
        return []

    if not isinstance(parsed, list):
        return []

    persisted: list[dict] = []
    parameter_proposals = 0
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"

    async with httpx.AsyncClient(timeout=10.0) as client:
        for proposal in parsed:
            if not isinstance(proposal, dict):
                continue

            proposal_type = proposal.get("type")
            try:
                priority = int(proposal.get("priority", 3))
            except (TypeError, ValueError):
                continue

            if not 1 <= priority <= 5:
                continue

            if proposal_type in ("new_parameter", "update_parameter"):
                if parameter_proposals >= 5:
                    continue

                error = validate_parameter_proposal(proposal)
                if error:
                    logger.info("skipping malformed parameter proposal: %s", error)
                    continue

                if (
                    proposal_type == "new_parameter"
                    and proposal["key"] not in existing_tunable_keys
                    and 3 + len(existing_tunable_keys) >= MAX_PARAMETERS
                ):
                    logger.info(
                        "skipping parameter proposal: parameter cap of %s reached",
                        MAX_PARAMETERS,
                    )
                    continue

                item = {
                    "app": PROPOSALS_APP,
                    "id": f"pr-{uuid.uuid4().hex[:12]}",
                    "type": proposal_type,
                    "key": proposal["key"],
                    "label": str(proposal.get("label", "")),
                    "value": str(proposal.get("value", "")),
                    "description": str(proposal.get("description", "")),
                    "category": str(proposal.get("category", "general")),
                    "priority": priority,
                    "kind": proposal.get("kind", "tunable"),
                    "check": str(proposal.get("check", "")),
                    "payoff": str(proposal.get("payoff", "")),
                    "status": "pending",
                    "created_at": _now(),
                }
                parameter_proposals += 1
            elif proposal_type == "new_guideline":
                item = {
                    "app": PROPOSALS_APP,
                    "id": f"pr-{uuid.uuid4().hex[:12]}",
                    "type": "new_guideline",
                    "title": str(proposal.get("title", "")),
                    "content": str(proposal.get("content", "")),
                    "category": str(proposal.get("category", "general")),
                    "priority": priority,
                    "status": "pending",
                    "created_at": _now(),
                }
            else:
                continue

            response = await client.post(
                url,
                json=item,
                headers=correlation_headers(),
            )

            if response.status_code != 200:
                logger.error(
                    "clio put proposal returned %s: %s",
                    response.status_code,
                    response.text[:300],
                )
                raise UpstreamError(
                    f"clio put proposal returned {response.status_code}"
                )

            saved = response.json().get("item", item)
            persisted.append(_without_app(saved))

    return persisted


async def list_proposals() -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json={
                "filter_expression": "app = :app",
                "expression_attr_values": {":app": PROPOSALS_APP},
            },
            headers=correlation_headers(),
        )

    if response.status_code != 200:
        logger.error(
            "clio scan proposals returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio scan proposals returned {response.status_code}")

    items = response.json().get("items", [])
    items = [_without_app(item) for item in items]
    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return items


async def apply_proposal(proposal_id: str, approve: bool) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{PROPOSALS_APP}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"id": proposal_id},
            headers=correlation_headers(),
        )

    if response.status_code == 404:
        return None
    if response.status_code != 200:
        logger.error(
            "clio get proposal returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio get proposal returned {response.status_code}")

    proposal = response.json().get("item")
    if not proposal:
        return None

    if approve and proposal.get("type") == "new_guideline":
        guideline = await upsert_guideline(
            {
                "title": proposal["title"],
                "content": proposal["content"],
                "category": proposal["category"],
                "priority": proposal["priority"],
                "tags": ["oracle-improved"],
            }
        )

        wiki_url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/wiki"
        async with httpx.AsyncClient(timeout=10.0) as client:
            wiki_response = await client.get(
                wiki_url,
                params={"id": "oracle"},
                headers=correlation_headers(),
            )

            if wiki_response.status_code == 200:
                wiki_item = wiki_response.json().get("item")
                if wiki_item:
                    content = wiki_item.get("content", "").rstrip()
                    bullet = (
                        f"- {guideline.get('id')} — {proposal['title']} "
                        f"(priority {proposal['priority']})"
                    )
                    wiki_item["content"] = f"{content}\n\n{bullet}"
                    wiki_item["updated_at"] = _now()

                    save_response = await client.post(
                        f"{settings.clio_svc_url.rstrip('/')}/vimal/item",
                        json=wiki_item,
                        headers=correlation_headers(),
                    )
                    if save_response.status_code != 200:
                        logger.error(
                            "clio put oracle wiki returned %s: %s",
                            save_response.status_code,
                            save_response.text[:300],
                        )
                        raise UpstreamError(
                            "clio put oracle wiki returned "
                            f"{save_response.status_code}"
                        )
            elif wiki_response.status_code != 404:
                logger.error(
                    "clio get oracle wiki returned %s: %s",
                    wiki_response.status_code,
                    wiki_response.text[:300],
                )
                raise UpstreamError(
                    f"clio get oracle wiki returned {wiki_response.status_code}"
                )

    elif approve and proposal.get("type") in ("new_parameter", "update_parameter"):
        try:
            await set_parameter(
                key=proposal["key"],
                label=proposal.get("label", ""),
                value=proposal.get("value", ""),
                description=proposal.get("description", ""),
                kind=proposal.get("kind", "tunable"),
                updated_by="admin",
            )
        except ValueError as exc:
            proposal["status"] = "rejected"
            proposal["rejection_reason"] = str(exc)
        else:
            proposal["status"] = "approved"

    elif approve and proposal.get("type") == "delete_parameter":
        try:
            await delete_parameter(proposal["key"], updated_by="oracle-review")
        except ValueError as exc:
            proposal["status"] = "rejected"
            proposal["rejection_reason"] = str(exc)
        else:
            proposal["status"] = "approved"

    if proposal.get("status") != "rejected":
        proposal["status"] = "approved" if approve else "rejected"

    async with httpx.AsyncClient(timeout=10.0) as client:
        put_response = await client.post(
            f"{settings.clio_svc_url.rstrip('/')}/vimal/item",
            json=proposal,
            headers=correlation_headers(),
        )

    if put_response.status_code != 200:
        logger.error(
            "clio put proposal status returned %s: %s",
            put_response.status_code,
            put_response.text[:300],
        )
        raise UpstreamError(
            f"clio put proposal status returned {put_response.status_code}"
        )

    updated = put_response.json().get("item", proposal)
    return _without_app(updated)


def _parameter_review_fingerprint(parameters: list[dict], decisions: list[dict]) -> str:
    """Deterministic fingerprint of the current parameter set + recent decisions."""
    parameter_signature = sorted(
        (parameter.get("key", ""), str(parameter.get("value", "")))
        for parameter in parameters
    )
    decision_signature = sorted(
        decision.get("question", "") for decision in decisions[:REVIEW_DECISION_WINDOW]
    )
    payload = json.dumps(
        {"parameters": parameter_signature, "decisions": decision_signature},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def _persist_review_proposal(proposal: dict) -> dict | None:
    """Validate + persist one LLM-emitted review proposal. Return the saved item or None."""
    proposal_type = proposal.get("type")
    reason = str(proposal.get("reason", "")).strip()
    if not reason:
        return None

    if proposal_type == "delete_parameter":
        key = proposal.get("key")
        if not isinstance(key, str) or key in SCOPE_PARAMETER_KEYS:
            return None
        if key in SEEDED_TUNABLE_KEYS:
            return None
        existing = await get_item(PARAMETERS_APP, key)
        if not isinstance(existing, dict):
            return None
        item = {
            "app": PROPOSALS_APP,
            "id": f"pr-{uuid.uuid4().hex[:12]}",
            "type": "delete_parameter",
            "key": key,
            "label": existing.get("label", ""),
            "value": existing.get("value", ""),
            "description": existing.get("description", ""),
            "kind": existing.get("kind", "tunable"),
            "reason": reason,
            "status": "pending",
            "created_at": _now(),
        }
    elif proposal_type in ("new_parameter", "update_parameter"):
        error = validate_parameter_proposal(proposal)
        if error:
            return None
        if proposal_type == "new_parameter":
            parameters = await get_parameters()
            existing_tunable_keys = {
                p["key"] for p in parameters if not p.get("read_only")
            }
            if (
                proposal["key"] not in existing_tunable_keys
                and 3 + len(existing_tunable_keys) >= MAX_PARAMETERS
            ):
                return None
        item = {
            "app": PROPOSALS_APP,
            "id": f"pr-{uuid.uuid4().hex[:12]}",
            "type": proposal_type,
            "key": proposal["key"],
            "label": str(proposal.get("label", "")),
            "value": str(proposal.get("value", "")),
            "description": str(proposal.get("description", "")),
            "category": str(proposal.get("category", "general")),
            "priority": int(proposal.get("priority", 3)),
            "kind": proposal.get("kind", "tunable"),
            "check": str(proposal.get("check", "")),
            "payoff": str(proposal.get("payoff", "")),
            "reason": reason,
            "status": "pending",
            "created_at": _now(),
        }
    else:
        return None

    await put_item(
        PROPOSALS_APP,
        item["id"],
        **{k: v for k, v in item.items() if k not in ("app", "id")},
    )
    return _without_app(item)


async def _generate_review_proposals(
    parameters: list[dict],
    decisions: list[dict],
    knowledge_context: str,
) -> list[dict]:
    parameter_context = "\n".join(
        f"- {parameter.get('key', '')}: {parameter.get('value', '')} "
        f"({parameter.get('description', '')}) "
        f"[kind={parameter.get('kind', 'tunable')}, "
        f"read_only={parameter.get('read_only', False)}]"
        for parameter in parameters
    )
    decision_context = "\n".join(
        f"Question: {decision.get('question', '')}\n"
        f"Decision: {decision.get('decision', '')}"
        for decision in decisions
    )
    knowledge_block = (
        f"\n\nRecent Oracle knowledge (digests/notes):\n{knowledge_context}"
        if knowledge_context
        else ""
    )
    system = (
        "You are the Business Oracle for Complete Automate, supporting Vimal Menon. "
        "You continuously tune your own runtime parameters."
    )
    prompt = (
        "Review the current parameters and recent decisions. Propose at most 3-5 "
        "parameter changes as a STRICT JSON array. Each proposal must be one of "
        "these shapes: "
        '{"type":"new_parameter","key":str,"label":str,"value":str,'
        '"description":str,"category":str,"priority":int,"kind":str,'
        '"check":str,"payoff":str,"reason":str}; '
        '{"type":"update_parameter","key":str,"label":str,"value":str,'
        '"description":str,"category":str,"priority":int,"kind":str,'
        '"check":str,"payoff":str,"reason":str}; or '
        '{"type":"delete_parameter","key":str,"reason":str}. '
        "Do NOT propose deleting scope-mirrored parameters "
        "(scope_text, in_scope, out_of_scope) or seeded tunables "
        "(risk_appetite, decision_criteria, escalation_threshold, response_style). "
        "Every proposal MUST carry a non-empty reason. "
        "Do not wrap the response in markdown.\n\n"
        f"Current parameters:\n{parameter_context}\n\n"
        f"Recent decisions:\n{decision_context}"
        f"{knowledge_block}"
    )

    system = await inject_active_lessons(ORACLE_AGENT_ID, system)
    raw_text = await generate_text(prompt, system)
    cleaned_text = raw_text.strip()

    if cleaned_text.startswith("```"):
        lines = cleaned_text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned_text = "\n".join(lines).strip()

    try:
        parsed = json.loads(cleaned_text)
    except (json.JSONDecodeError, TypeError):
        return []

    return parsed if isinstance(parsed, list) else []


async def run_parameter_review() -> dict:
    """Propose-only daily review of Oracle parameters. Deterministic no-op suppression."""
    parameters = await get_parameters()
    decisions = await list_decisions()
    knowledge_context = await get_knowledge_context()
    fingerprint = _parameter_review_fingerprint(parameters, decisions)

    last = await get_item(REVIEWS_APP, REVIEW_FINGERPRINT_ID)
    last_fingerprint = last.get("fingerprint") if isinstance(last, dict) else None
    if last_fingerprint == fingerprint:
        await record_parameter_review(
            actor="oracle-review", no_op=True, fingerprint=fingerprint, proposals=[]
        )
        logger.info("oracle parameter review: no change since last run")
        return {
            "proposals_emitted": 0,
            "no_op": True,
            "skipped_reasons": ["no change since last review"],
        }

    try:
        raw_proposals = await _generate_review_proposals(
            parameters, decisions, knowledge_context
        )
    except Exception as exc:  # noqa: BLE001 — fail-soft on LLM failure
        logger.error("oracle parameter review LLM failed: %s", exc)
        raw_proposals = []

    emitted: list[dict] = []
    skipped_reasons: list[str] = []
    for proposal in raw_proposals[:5]:
        saved = await _persist_review_proposal(proposal)
        if saved is None:
            skipped_reasons.append("malformed/guardrail-rejected proposal")
        else:
            emitted.append(saved)

    await put_item(
        REVIEWS_APP,
        REVIEW_FINGERPRINT_ID,
        fingerprint=fingerprint,
        updated_at=_now(),
    )
    await record_parameter_review(
        actor="oracle-review",
        no_op=len(emitted) == 0,
        fingerprint=fingerprint,
        proposals=[
            {
                "type": p.get("type"),
                "key": p.get("key"),
                "reason": p.get("reason", ""),
            }
            for p in emitted
        ],
    )
    return {
        "proposals_emitted": len(emitted),
        "no_op": len(emitted) == 0,
        "skipped_reasons": skipped_reasons,
    }


async def oracle_focus() -> dict:
    guidelines = await list_guidelines()
    # Only in-scope decisions (a deferred/out-of-scope question has an empty decision).
    decisions = [d for d in await list_decisions() if d.get("decision")]
    state = await _get_focus_state()
    active_profile = "admin"
    try:
        active_profile = await get_active_profile() or "admin"
    except Exception as exc:
        logger.warning("oracle: active scope profile lookup failed: %s", exc)
    active_focus = await get_active_focus_area(profile=active_profile)
    derived_focuses: list[str] = []
    derived_context = ""
    try:
        profile = await scope_profiles.get_profile(active_profile)
        if profile:
            derived_focuses = derive_focus_areas(profile)["focuses"]
            if derived_focuses:
                intent = profile.get("business_intent") or {}
                parts = [
                    intent.get("what") or intent.get("product"),
                    intent.get("audience"),
                    *(intent.get("goals") or []),
                    *(intent.get("metrics") or []),
                    *(intent.get("outcomes") or []),
                ]
                intent_text = "; ".join(part for part in parts if part)
                if intent_text:
                    derived_context = f"\n\nBusiness intent for profile {active_profile}: {intent_text}."
                derived_context += (
                    f"\n\nDerived focus areas for profile {active_profile}: "
                    f"{', '.join(derived_focuses)}."
                )
    except Exception as exc:
        logger.warning("oracle: failed to load derived focus context: %s", exc)
    focused = state["focused"]
    defocused = state["defocused"]

    top_guidelines = guidelines[:5]
    recent_decisions = decisions[:5]

    focus_line = (
        "\n\nExplicit focus targets (the PO asked you to focus on these): "
        f"{', '.join(focused)}."
        if focused
        else ""
    )
    active_focus_line = (
        f"\n\nThe active focus area (selected on the dashboard) is: {active_focus}."
        if active_focus
        else ""
    )
    progress_ctx = ""
    try:
        backlog = await get_backlog()
        rollup = await rollup_story_features()
        progress_ctx = _progress_context(rollup, _recently_completed(backlog))
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "oracle: failed to load progress for focus, falling back to "
            "guidelines/decisions: %s",
            exc,
        )

    if progress_ctx:
        scope_text = await get_scope_text()
        system = (
            "You are the Business Oracle for Complete Automate, supporting Vimal "
            "Menon. Summarize your current focus, which is "
            f"within this scope: {scope_text}"
        )
        prompt = (
            "Summarize in 2-3 specific sentences what the Business Oracle is "
            "currently focused on and why, based on the CURRENT product progress "
            "(feature completion, recently completed stories, and pending work) "
            "below. Do not invent data. Describe ONLY the in-scope focus. Do NOT "
            "mention any out-of-scope topics.\n\n"
            f"{progress_ctx}{focus_line}{active_focus_line}{derived_context}"
        )
        system = await inject_active_lessons(ORACLE_AGENT_ID, system)
        focus = await generate_text(prompt, system)
    elif not (top_guidelines or recent_decisions or derived_focuses):
        focus = (
            "No guidelines or decisions yet. Add guidelines to give the Oracle a focus."
        )
    else:
        guideline_context = "\n".join(
            f"[{guideline.get('id')}] {guideline.get('title', '')} — "
            f"{guideline.get('content', '')}"
            for guideline in top_guidelines
        )
        decision_context = "\n".join(
            f"Question: {decision.get('question', '')}\n"
            f"Decision: {decision.get('decision', '')}"
            for decision in recent_decisions
        )
        scope_text = await get_scope_text()
        knowledge_context = await get_knowledge_context()
        knowledge_block = (
            f"\n\nRecent Oracle knowledge (digests/notes):\n{knowledge_context}"
            if knowledge_context
            else ""
        )
        system = (
            "You are the Business Oracle for Complete Automate, supporting Vimal "
            "Menon. Summarize your current focus, which is "
            f"within this scope: {scope_text}"
        )
        prompt = (
            "Summarize in 2-3 specific sentences what the Business Oracle is "
            "currently focused on and why, based on the top-priority guidelines "
            "and recent decisions below, using profile context when provided. "
            "Do not invent guidelines. Describe ONLY "
            "the in-scope focus. Do NOT mention any "
            "out-of-scope topics.\n\n"
            f"Top guidelines:\n{guideline_context}\n\n"
            f"Recent decisions:\n{decision_context}"
            f"{focus_line}"
            f"{active_focus_line}"
            f"{derived_context}"
            f"{knowledge_block}"
        )
        system = await inject_active_lessons(ORACLE_AGENT_ID, system)
        focus = await generate_text(prompt, system)

    await profile_guardrails.capture_agent_run(
        "oracle",
        active_profile,
        focus=active_focus,
        focus_source="profile" if active_focus else "fallback",
        run_id=None,
    )
    return {
        "focus": focus,
        "top_guidelines": top_guidelines,
        "recent_decisions": recent_decisions,
        "focused": focused,
        "defocused": defocused,
        "active_focus": active_focus,
        "active_profile": active_profile,
        "derived_focus_areas": derived_focuses,
    }


async def _get_focus_state() -> dict:
    """Read the Oracle's persistent focus/defocus state (fail-soft)."""
    item = await get_item(ORACLE_FOCUS_APP, ORACLE_FOCUS_ID)
    if not item:
        return {"focused": [], "defocused": []}
    focused = item.get("focused") if isinstance(item.get("focused"), list) else []
    defocused = item.get("defocused") if isinstance(item.get("defocused"), list) else []
    return {"focused": focused, "defocused": defocused}


async def _save_focus_state(state: dict) -> None:
    """Persist the Oracle's focus/defocus state to Clio."""
    await put_item(
        ORACLE_FOCUS_APP,
        ORACLE_FOCUS_ID,
        focused=state["focused"],
        defocused=state["defocused"],
    )


async def _append_focus_to_wiki(action: str, target: str) -> None:
    """Append a focus/defocus change to the Oracle wiki article (fail-soft)."""
    verb = "FOCUS" if action == "focus" else "DEFOCUS"
    now = _now()
    block = f"- [{now}] **{verb}** — {target}"
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/wiki"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"id": "oracle"},
            headers=correlation_headers(),
        )
        if response.status_code == 404:
            return
        if response.status_code != 200:
            logger.error(
                "clio get oracle wiki returned %s: %s",
                response.status_code,
                response.text[:300],
            )
            raise UpstreamError(f"clio get oracle wiki returned {response.status_code}")
        wiki_item = response.json().get("item")
        if not wiki_item:
            return
        wiki_item["content"] = f"{wiki_item.get('content', '').rstrip()}\n\n{block}"
        wiki_item["updated_at"] = now
        save_response = await client.post(
            url,
            json=wiki_item,
            headers=correlation_headers(),
        )
    if save_response.status_code != 200:
        logger.error(
            "clio put oracle wiki returned %s: %s",
            save_response.status_code,
            save_response.text[:300],
        )
        raise UpstreamError(
            f"clio put oracle wiki returned {save_response.status_code}"
        )


async def focus_chat(message: str) -> dict:
    """Classify and apply a PO focus/defocus chat message.

    Returns a dict with keys: action ("focus"|"defocus"|"clarify"),
    target (str), clarifying_question (str), focused (list[str]),
    defocused (list[str]).
    """
    message = (message or "").strip()

    # Fetch active backlog fail-soft (a Linear outage must not break a
    # simple focus command).
    backlog = await fail_soft_call(
        get_backlog,
        default=[],
        logger=logger,
        message="oracle: failed to load backlog for focus/defocus classification",
    )
    active = [
        story
        for story in backlog
        if normalize_state(story.get("state")) not in {"Done", "Canceled"}
    ]
    story_context = (
        "\n".join(
            f"- {story.get('identifier')} — {story.get('title')}" for story in active
        )
        or "(no active stories)"
    )

    scope_text = await get_scope_text()
    knowledge_context = await get_knowledge_context()
    system = (
        "You are the Business Oracle for Complete Automate. The Product Owner "
        "sends you a short chat message telling you which story or feature to "
        "focus on next, or which to defocus/deprioritize. Map the message to a "
        f"known story or feature from the active backlog. Your scope is: {scope_text} "
        "flag out-of-scope requests as defer/out-of-scope rather than acting on them."
    )
    knowledge_block = (
        f"\n\nRecent Oracle knowledge (digests/notes, for feature context):\n{knowledge_context}"
        if knowledge_context
        else ""
    )
    prompt = (
        "Classify the following message into one of three intents and return "
        'STRICT JSON with exactly these keys: "action" (one of "focus", '
        '"defocus", "clarify"), "target" (string: the story identifier or '
        'feature name), and "clarifying_question" (string). '
        "If the message clearly names a story or feature to focus on, set action "
        'to "focus" and target to that identifier or feature name. '
        "If it clearly names one to defocus/deprioritize, set action to "
        '"defocus". '
        "If the message is ambiguous, names no recognizable story/feature from the "
        "active backlog, or names something outside the Oracle scope, set "
        'action to "clarify", target to an empty string, and clarifying_question '
        "to a specific question that disambiguates. "
        "Do not wrap the JSON in markdown.\n\n"
        f"Active backlog stories:\n{story_context}\n\n"
        f"Message: {message}"
        f"{knowledge_block}"
    )
    system = await inject_active_lessons(ORACLE_AGENT_ID, system)
    raw_text = await generate_text(prompt, system)
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    state = await _get_focus_state()

    try:
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict):
            raise ValueError("not an object")
    except (json.JSONDecodeError, TypeError, ValueError):
        return {
            "action": "clarify",
            "target": "",
            "clarifying_question": "Could not parse the focus instruction. Please name a story or feature.",
            "focused": state["focused"],
            "defocused": state["defocused"],
        }

    action = parsed.get("action")
    target = str(parsed.get("target", "") or "").strip()
    clarifying_question = str(parsed.get("clarifying_question", "") or "").strip()

    if action not in {"focus", "defocus"} or not target:
        return {
            "action": "clarify",
            "target": "",
            "clarifying_question": clarifying_question
            or "Could not recognize that story or feature. Please specify a story identifier or title.",
            "focused": state["focused"],
            "defocused": state["defocused"],
        }

    if action == "focus":
        state["defocused"] = [t for t in state["defocused"] if t != target]
        if target not in state["focused"]:
            state["focused"].append(target)
    else:
        state["focused"] = [t for t in state["focused"] if t != target]
        if target not in state["defocused"]:
            state["defocused"].append(target)

    await _save_focus_state(state)
    await _append_focus_to_wiki(action, target)

    return {
        "action": action,
        "target": target,
        "clarifying_question": "",
        "focused": state["focused"],
        "defocused": state["defocused"],
    }


async def gap_report() -> dict:
    from code_analysis import analysis_for_story, analysis_line

    guidelines = await list_guidelines()
    backlog = await get_backlog()

    active_backlog = [
        story
        for story in backlog
        if normalize_state(story.get("state")) not in {"Done", "Canceled"}
    ]

    guideline_context = json.dumps(
        [
            {
                "id": guideline.get("id"),
                "title": guideline.get("title"),
                "content": guideline.get("content"),
            }
            for guideline in guidelines
        ],
        ensure_ascii=False,
    )
    backlog_items = []
    for story in active_backlog[:25]:
        backlog_items.append(
            {
                "identifier": story.get("identifier"),
                "title": story.get("title"),
                "priority": story.get("priority"),
                "code_cost": analysis_line(await analysis_for_story(story)) or None,
            }
        )
    backlog_context = json.dumps(backlog_items, ensure_ascii=False)
    system = (
        "You are the Business Oracle for Complete Automate. Identify gaps between "
        "the desired baseline and the current backlog."
    )
    prompt = (
        "Compare the baseline guidelines against the active backlog below. Identify "
        "meaningful gaps where the backlog does not adequately address the baseline. "
        "Return a STRICT JSON array of gaps. Each gap must be an object with exactly "
        'these fields: {"title": str, "description": str, '
        '"severity": "high"|"medium"|"low", "priority": int}. '
        "Priority must be an integer from 1 to 5. Do not wrap the response in "
        "markdown.\n\n"
        f"Baseline guidelines:\n{guideline_context}\n\n"
        f"Active backlog:\n{backlog_context}"
    )

    system = await inject_active_lessons(ORACLE_AGENT_ID, system)
    raw_text = await generate_text(prompt, system)
    cleaned_text = raw_text.strip()

    if cleaned_text.startswith("```"):
        lines = cleaned_text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned_text = "\n".join(lines).strip()

    gaps: list[dict] = []
    try:
        parsed = json.loads(cleaned_text)
        if isinstance(parsed, list):
            for gap in parsed:
                if not isinstance(gap, dict):
                    continue

                severity = gap.get("severity", "medium")
                if severity not in {"high", "medium", "low"}:
                    continue

                try:
                    priority = int(gap.get("priority", 3))
                except (TypeError, ValueError):
                    continue

                if not 1 <= priority <= 5:
                    continue

                gaps.append(
                    {
                        "title": str(gap.get("title", "")),
                        "description": str(gap.get("description", "")),
                        "severity": severity,
                        "priority": priority,
                    }
                )
    except (json.JSONDecodeError, TypeError, ValueError):
        gaps = []

    return {"gaps": gaps, "baseline": guidelines}


async def list_questions() -> list[dict]:
    items = [_without_app(item) for item in await query_items(QUESTIONS_APP)]
    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return items


async def ask_question(question: str) -> dict:
    item = {
        "app": QUESTIONS_APP,
        "id": f"q-{uuid.uuid4().hex[:12]}",
        "question": question,
        "answer": "",
        "status": "pending",
        "created_at": _now(),
        "answered_at": None,
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, json=item, headers=correlation_headers())

    if response.status_code != 200:
        logger.error(
            "clio put question returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio put question returned {response.status_code}")

    saved = response.json().get("item", item)
    return _without_app(saved)


async def build_knowledge_item(body: dict) -> dict:
    """Persist a knowledge entry in Clio KV keyed by KNOWLEDGE_APP + id.

    Sets ISO-8601 ``created_at``/``updated_at`` timestamps, logs an info line
    on publish, and fails soft (``logger.error`` + empty dict) on any Clio
    failure.
    """
    try:
        knowledge_id = str(body.get("id") or f"kn-{uuid.uuid4().hex[:12]}")
        existing = await get_item(KNOWLEDGE_APP, knowledge_id)
        now = _now()
        item = {
            "app": KNOWLEDGE_APP,
            "id": knowledge_id,
            "title": body.get("title", ""),
            "content": body.get("content", ""),
            "tags": list(body.get("tags") or []),
            "author": body.get("author", ""),
            "metadata": dict(body.get("metadata") or {}),
            "created_at": existing.get("created_at", now) if existing else now,
            "updated_at": now,
        }
        await put_item(
            KNOWLEDGE_APP,
            knowledge_id,
            **{key: value for key, value in item.items() if key not in ("app", "id")},
        )
        logger.info("oracle: published knowledge item %s", knowledge_id)
        return item
    except Exception as exc:
        logger.error("oracle: failed to build knowledge item: %s", exc)
        return {}


async def list_knowledge_items() -> list[dict]:
    """List stored Oracle knowledge items, failing soft on Clio errors."""
    try:
        items = await query_items(KNOWLEDGE_APP)
        return [
            _without_app(item)
            for item in items
            if isinstance(item, dict) and item.get("app") == KNOWLEDGE_APP
        ]
    except Exception as exc:
        logger.error("oracle: failed to list knowledge items: %s", exc)
        return []


async def _append_knowledge(block: str) -> None:
    existing = await get_item(KNOWLEDGE_APP, KNOWLEDGE_ID)
    content = (existing.get("content") or "") if existing else ""
    new_content = f"{content.rstrip()}\n\n{block}" if content.strip() else block
    await put_item(KNOWLEDGE_APP, KNOWLEDGE_ID, content=new_content, updated_at=_now())


async def get_knowledge() -> dict:
    item = await get_item(KNOWLEDGE_APP, KNOWLEDGE_ID)
    return {
        "content": item.get("content", "") if item else "",
        "updated_at": item.get("updated_at") if item else None,
    }


KNOWLEDGE_PROMPT_CHARS = 3000


async def get_knowledge_context(max_chars: int = KNOWLEDGE_PROMPT_CHARS) -> str:
    """Return the most recent slice of the Oracle knowledge log for prompt context."""
    knowledge = await fail_soft_call(
        get_knowledge,
        default={},
        logger=logger,
        message="oracle: failed to load knowledge context",
    )
    content = (knowledge or {}).get("content") or ""
    content = content.strip()
    if not content:
        return ""
    if len(content) > max_chars:
        content = content[-max_chars:]
        # start at the next newline to avoid a partial first line
        newline = content.find("\n")
        if newline != -1:
            content = content[newline + 1 :]
    return content


async def answer_question(question_id: str, answer: str) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{QUESTIONS_APP}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"id": question_id},
            headers=correlation_headers(),
        )

    if response.status_code == 404:
        return None
    if response.status_code != 200:
        logger.error(
            "clio get question returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio get question returned {response.status_code}")

    stored = response.json().get("item")
    if not stored:
        return None

    stored["answer"] = answer
    stored["status"] = "answered"
    stored["answered_at"] = _now()

    put_url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        put_response = await client.post(
            put_url,
            json=stored,
            headers=correlation_headers(),
        )

    if put_response.status_code != 200:
        logger.error(
            "clio put question answer returned %s: %s",
            put_response.status_code,
            put_response.text[:300],
        )
        raise UpstreamError(
            f"clio put question answer returned {put_response.status_code}"
        )

    await _append_knowledge(
        f"- [{stored['answered_at']}] **Q:** {stored['question']} — **A:** {answer}"
    )
    return _without_app(put_response.json().get("item", stored))


async def _fingerprint(
    active: list[dict],
    per_feature_done: list[tuple[str, int]] | None = None,
    pending_counts: list[tuple[str, int]] | None = None,
    newly_done_ids: list[str] | None = None,
) -> str:
    return json.dumps(
        {
            "active": sorted(
                (story.get("identifier"), story.get("state"), story.get("title"))
                for story in active
            ),
            "per_feature_done": sorted(per_feature_done or []),
            "pending_counts": sorted(pending_counts or []),
            "newly_done_ids": sorted(newly_done_ids or []),
        },
        ensure_ascii=False,
        sort_keys=True,
    )


async def _get_digest_state() -> dict:
    item = await get_item(DIGEST_STATE_APP, DIGEST_STATE_ID)
    return {
        "fingerprint": item.get("fingerprint") if item else None,
        "last_digest_at": item.get("last_digest_at") if item else None,
    }


async def _save_digest_state(fingerprint: str) -> None:
    await put_item(
        DIGEST_STATE_APP,
        DIGEST_STATE_ID,
        fingerprint=fingerprint,
        last_digest_at=_now(),
    )


async def digest_po_updates() -> dict:
    backlog = await get_backlog()
    active = [
        story
        for story in backlog
        if normalize_state(story.get("state")) not in {"Done", "Canceled"}
    ]
    rollup = await fail_soft_call(
        rollup_story_features,
        default=None,
        logger=logger,
        message="oracle: failed to load progress for digest",
    )

    if rollup is None:
        fingerprint = await _fingerprint(active)
    else:
        per_feature_done = sorted(
            (feature.get("feature"), feature.get("done", 0))
            for feature in rollup.get("features", [])
        )
        pending_counts = sorted(
            (
                feature.get("feature"),
                feature.get("total", 0) - feature.get("done", 0),
            )
            for feature in rollup.get("features", [])
        )
        recently_completed = _recently_completed(backlog)
        newly_done_ids = sorted(
            str(story.get("identifier"))
            for story in recently_completed
            if story.get("identifier")
        )
        fingerprint = await _fingerprint(
            active, per_feature_done, pending_counts, newly_done_ids
        )
    state = await _get_digest_state()

    if state.get("fingerprint") == fingerprint:
        return {
            "updated": False,
            "summary": "No new information available since the last digest.",
            "last_digest_at": state.get("last_digest_at"),
        }

    scope_text = await get_scope_text()
    system = (
        "You are the Business Oracle for Complete Automate, supporting Vimal Menon. "
        "Summarize the product owner's current progress into a concise knowledge "
        "update for the Oracle's knowledge base. Scope is: "
        f"{scope_text}"
    )
    if rollup is None:
        story_context = (
            "\n".join(
                f"- {story.get('identifier')} [{story.get('state')}] {story.get('title')}"
                for story in active
            )
            or "(no active stories)"
        )
        prompt = (
            "Summarize the product owner's current active backlog below into a concise "
            "2-4 sentence knowledge update. Focus on what is being worked on, the "
            "highest-priority items, and any notable gaps. Do not invent stories. Do "
            "not mention out-of-scope topics.\n\n"
            "Active backlog:\n" + story_context
        )
    else:
        prompt = (
            "Summarize the product owner's CURRENT PROGRESS below into a concise "
            "2-4 sentence knowledge update. Include per-feature done/total progress, "
            "recently completed stories, and what is pending/next. Do not invent "
            "stories. Do not mention out-of-scope topics.\n\n"
            + _progress_context(rollup, _recently_completed(backlog))
        )
    system = await inject_active_lessons(ORACLE_AGENT_ID, system)
    summary = (await generate_text(prompt, system)).strip()
    now = _now()
    await _append_knowledge(f"- [{now}] **Digest:** {summary}")
    await _save_digest_state(fingerprint)
    return {"updated": True, "summary": summary, "last_digest_at": now}


async def sync_oracle_po() -> dict:
    """One Oracle<->PO sync cycle (COM-825).

    Refresh the Oracle's knowledge from the Product Owner's current backlog
    (fingerprint-gated, so it is a no-op when nothing changed), then recompute
    the Oracle's focus. Returns the live scope + freshly-computed focus so a
    scheduled caller (the hourly cron) can surface an up-to-date status.

    Fail-soft per step: a knowledge-refresh or focus error is captured in the
    result rather than aborting the whole sync.
    """
    digest_result: dict = {}
    try:
        digest_result = await digest_po_updates()
    except Exception as exc:  # noqa: BLE001 — sync must not abort on one failed step
        logging.getLogger(__name__).error(
            "sync_oracle_po: digest_po_updates failed: %s", exc
        )
        digest_result = {
            "updated": False,
            "summary": f"(knowledge refresh failed: {exc})",
        }

    focus_text = ""
    try:
        focus_result = await oracle_focus()
        focus_text = (focus_result.get("focus") or "").strip()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).error(
            "sync_oracle_po: oracle_focus failed: %s", exc
        )

    try:
        scope_text = (await get_scope_text()).strip()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).error(
            "sync_oracle_po: get_scope_text failed: %s", exc
        )
        scope_text = ""

    return {
        "synced_at": _now(),
        "scope_text": scope_text,
        "focus": focus_text,
        "digest_updated": bool(digest_result.get("updated")),
        "digest_summary": digest_result.get("summary", ""),
    }
