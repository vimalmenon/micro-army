"""Daily digest that turns recent agent outcomes into bounded, versioned lessons."""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from agent_lessons import (
    AGENT_LESSONS_APP,
    MAX_LESSON_CHARS,
    MAX_LESSONS,
    STATUS_ACTIVE,
    _coerce_count,
    _coerce_lessons,
    _scope_key,
)
from agent_outcomes import list_outcomes
from clio_client import get_item_strict as get_item
from clio_client import put_item
from pythia_client import generate_text

LESSON_SETS_APP = "agent-lesson-sets"
DEFAULT_DIGEST_LESSONS = 3
MAX_DIGEST_LESSONS = 5
MAX_DIGEST_OUTCOMES = 50
MAX_EVIDENCE_CHARS = 300

DIGEST_SYSTEM_PROMPT = (
    "You distill prior agent outcomes into a small set of reusable, evidence-backed "
    "lessons. Return ONLY a JSON array. Never invent outcome ids or evidence."
)

logger = logging.getLogger(__name__)


class LessonSetNotFoundError(ValueError):
    """No matching lesson-set version exists for the agent."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_agent_id(agent_id: str) -> str:
    key = _strip(agent_id)
    if not key:
        raise ValueError("agent_id is required")
    return key


def _outcome_field(outcome: object, field: str, default=None):
    if isinstance(outcome, dict):
        return outcome.get(field, default)
    return getattr(outcome, field, default)


def _outcome_details(outcome: object) -> dict:
    details = _outcome_field(outcome, "details")
    return details if isinstance(details, dict) else {}


def _outcome_profile(outcome: object) -> str:
    details = _outcome_details(outcome)
    return (
        _strip(_outcome_field(outcome, "profile"))
        or _strip(details.get("profile"))
        or _strip(details.get("profile_id"))
    )


def _profile_key(agent_id: str, profile_id: str | None) -> tuple[str, dict]:
    if profile_id is None:
        return agent_id, {}
    profile_id = _strip(profile_id)
    if not profile_id:
        raise ValueError("profile_id is required for profile scope")
    return _scope_key("profile", profile_id), {"profile_id": profile_id}


def _normalize_lesson_text(text: str) -> str:
    normalized = re.sub(r"[\W_]+", " ", text.casefold())
    return normalized.strip()


def _clean_text(text: object) -> str:
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


VERIFIED_OUTCOME_SIGNALS = {
    "suggestion_verified",
    "ux_verified",
    "post_ship_verified",
}
NEGATIVE_VERIFIED_SIGNALS = {"suggestion_not_landed"}


def outcome_weight(outcome: object) -> int:
    """Weight post-ship verified outcomes above unverified claims."""
    signal = _strip(_outcome_field(outcome, "signal")).casefold()
    details = _outcome_field(outcome, "details")
    details = details if isinstance(details, dict) else {}
    verdict = _strip(details.get("verdict")).casefold()
    if signal in VERIFIED_OUTCOME_SIGNALS or verdict == "verified":
        return 3
    if signal in NEGATIVE_VERIFIED_SIGNALS or verdict == "not_landed":
        return 2
    return 1


def _outcome_rows(outcomes: list) -> list[dict]:
    rows = []
    for outcome in outcomes:
        outcome_id = _strip(_outcome_field(outcome, "id"))
        if not outcome_id:
            continue
        rows.append(
            {
                "outcome_id": outcome_id,
                "agent_id": _strip(_outcome_field(outcome, "agent_id")),
                "source": _strip(_outcome_field(outcome, "source")),
                "signal": _strip(_outcome_field(outcome, "signal")),
                "story_id": _strip(_outcome_field(outcome, "story_id")),
                "profile": _outcome_profile(outcome),
                "timestamp": _strip(_outcome_field(outcome, "timestamp")),
                "evidence": _strip(_outcome_field(outcome, "evidence"))[
                    :MAX_EVIDENCE_CHARS
                ],
                "weight": outcome_weight(outcome),
            }
        )
    rows.sort(key=lambda row: -int(row["weight"]))
    return rows


def _parse_raw_entries(raw: str) -> list:
    text = raw.strip() if isinstance(raw, str) else ""
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().lower() in {"```", "```json"}:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        data = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("agent lessons digest returned invalid JSON") from exc
    if isinstance(data, dict):
        data = data.get("lessons")
    if not isinstance(data, list):
        raise ValueError("agent lessons digest expected a JSON list of lessons")
    return data


def _candidate_source_ids(entry: dict, provenance: object) -> list[str]:
    candidates: list[str] = []
    values = [
        entry.get("source_outcome_id"),
        entry.get("source_outcome_ids"),
        entry.get("outcome_ids"),
        entry.get("outcome_id"),
    ]
    if isinstance(provenance, dict):
        values.extend(
            [
                provenance.get("source_outcome_id"),
                provenance.get("source_outcome_ids"),
                provenance.get("outcome_ids"),
                provenance.get("outcome_id"),
            ]
        )
    for value in values:
        if isinstance(value, str):
            for item in re.split(r"[,;\s]+", value):
                if item:
                    candidates.append(item)
        elif isinstance(value, list):
            candidates.extend(item for item in value if isinstance(item, str) and item)
    return list(dict.fromkeys(candidates))


def _extract_provenance(
    entry: dict, outcome_by_id: dict[str, dict]
) -> tuple[list[str], str] | None:
    provenance = entry.get("provenance")
    nested_evidence = (
        _strip(provenance.get("evidence")) if isinstance(provenance, dict) else ""
    )
    if not nested_evidence and isinstance(provenance, str):
        nested_evidence = _strip(provenance)
    source_ids = [
        outcome_id
        for outcome_id in _candidate_source_ids(entry, provenance)
        if outcome_id in outcome_by_id
    ]
    if not source_ids:
        return None
    source_ids = list(dict.fromkeys(source_ids))
    evidence = _strip(entry.get("evidence")) or nested_evidence
    if not evidence:
        referenced = outcome_by_id[source_ids[0]]
        evidence = (
            _strip(referenced.get("evidence"))
            or _strip(referenced.get("signal"))
            or f"Outcome {source_ids[0]}"
        )
    return source_ids, _truncate(evidence, MAX_EVIDENCE_CHARS)


def _make_digest_lesson(
    agent_id: str, text: str, source_ids: list[str], evidence: str, weight: int = 1
) -> dict:
    now = _now()
    provenance = {
        "source_outcome_id": source_ids[0],
        "evidence": evidence,
        "weight": weight,
        "verified": weight >= 2,
    }
    lesson = {
        "id": uuid4().hex[:12],
        "agent_id": agent_id,
        "text": text,
        "source_outcome_id": source_ids[0],
        "evidence": evidence,
        "provenance": provenance,
        "created_at": now,
        "hit_count": 0,
        "status": STATUS_ACTIVE,
        "retired_at": None,
        "scope": "role",
        "scope_id": agent_id,
        "profile_id": "",
        "evidence_count": len(source_ids),
        "version": 1,
        "updated_at": now,
        "approvals": [],
        "history": [
            {
                "version": 1,
                "action": "created",
                "at": now,
                "scope": "role",
                "scope_id": agent_id,
                "source": "digest",
                "outcome_ids": list(source_ids),
            }
        ],
    }
    if len(source_ids) > 1:
        lesson["source_outcome_ids"] = list(source_ids)
    return lesson


def _build_prompt(
    agent_id: str,
    outcome_rows: list[dict],
    existing_texts: list[str],
    max_lessons: int,
) -> str:
    outcomes_json = json.dumps(outcome_rows, ensure_ascii=False)
    existing_json = json.dumps(
        [_truncate(text, MAX_LESSON_CHARS) for text in existing_texts[:50]],
        ensure_ascii=False,
    )
    return (
        "Create at most "
        f"{max_lessons} reusable lesson(s) for agent '{agent_id}' from these recent outcomes.\n"
        f"Recent outcomes JSON:\n{outcomes_json}\n\n"
        f"Existing lessons (do NOT duplicate):\n{existing_json}\n\n"
        "Return ONLY a JSON array of objects in this exact shape:\n"
        '[{"text": "...", "source_outcome_id": "<exact outcome_id from the JSON above>", '
        '"evidence": "short evidence from that outcome"}]\n'
        f"Rules: at most {max_lessons} lessons; each text <= {MAX_LESSON_CHARS} characters; "
        "every lesson must reference an exact outcome_id from the input; do not duplicate "
        "existing lessons; use short practical imperative text; prefer higher-weight "
        "outcomes (weight 3 = post-ship verified, weight 2 = verified not landed, "
        "weight 1 = unverified/inconclusive); return [] when no new lesson is supported."
    ).strip()


async def generate_digest_lessons(
    agent_id: str,
    outcomes: list,
    existing_texts: list[str],
    max_lessons: int,
) -> tuple[list[dict], dict]:
    """Ask the model for bounded lessons and validate provenance/dedupe/caps."""
    outcome_rows = _outcome_rows(outcomes)
    outcome_by_id = {row["outcome_id"]: row for row in outcome_rows}
    prompt = _build_prompt(agent_id, outcome_rows, existing_texts, max_lessons)
    raw = await generate_text(prompt, system=DIGEST_SYSTEM_PROMPT)
    entries = _parse_raw_entries(raw)

    seen = {
        normalized
        for text in existing_texts
        if (normalized := _normalize_lesson_text(text))
    }
    accepted: list[dict] = []
    skipped_duplicates: list[str] = []
    rejected_no_provenance: list[str] = []
    skipped_cap = 0
    for entry in entries:
        if not isinstance(entry, dict):
            rejected_no_provenance.append(str(entry)[:100])
            continue
        text = _clean_text(entry.get("text") or entry.get("lesson"))
        if not text:
            rejected_no_provenance.append("(empty lesson text)")
            continue
        provenance = _extract_provenance(entry, outcome_by_id)
        if provenance is None:
            rejected_no_provenance.append(text[:100])
            continue
        source_ids, evidence = provenance
        text = _truncate(text, MAX_LESSON_CHARS)
        normalized = _normalize_lesson_text(text)
        if normalized in seen:
            skipped_duplicates.append(text[:100])
            continue
        seen.add(normalized)
        if len(accepted) >= max_lessons:
            skipped_cap += 1
            continue
        source_weight = max(
            (outcome_by_id[outcome_id].get("weight", 1) for outcome_id in source_ids),
            default=1,
        )
        accepted.append(
            _make_digest_lesson(agent_id, text, source_ids, evidence, source_weight)
        )

    counts = {
        "generated": len(entries),
        "skipped_duplicates": skipped_duplicates,
        "rejected_no_provenance": rejected_no_provenance,
        "skipped_cap": skipped_cap,
    }
    return accepted, counts


def _coerce_sets_doc(doc: object, key: str) -> dict:
    raw = doc if isinstance(doc, dict) else {}
    versions = []
    for entry in raw.get("versions") if isinstance(raw.get("versions"), list) else []:
        if not isinstance(entry, dict):
            continue
        version = _coerce_count(entry.get("version"))
        if version < 1:
            continue
        versions.append(
            {
                **deepcopy(
                    {
                        key_: value
                        for key_, value in entry.items()
                        if key_ not in {"app", "id"}
                    }
                ),
                "version": version,
                "created_at": _strip(entry.get("created_at")),
                "previous_version": _coerce_count(entry.get("previous_version")),
                "outcome_ids": (
                    [
                        item
                        for item in (entry.get("outcome_ids") or [])
                        if isinstance(item, str) and item
                    ]
                    if isinstance(entry.get("outcome_ids"), list)
                    else []
                ),
                "lessons": (
                    deepcopy(entry.get("lessons"))
                    if isinstance(entry.get("lessons"), list)
                    else []
                ),
                "previous_lessons": (
                    deepcopy(entry.get("previous_lessons"))
                    if isinstance(entry.get("previous_lessons"), list)
                    else []
                ),
                "source": _strip(entry.get("source")) or "digest",
            }
        )
    versions.sort(key=lambda item: item["version"])
    current = _coerce_count(
        raw.get("current_version"), versions[-1]["version"] if versions else 0
    )
    rollbacks = raw.get("rollbacks")
    return {
        "agent_id": key,
        "current_version": current,
        "versions": versions,
        "rollbacks": deepcopy(rollbacks) if isinstance(rollbacks, list) else [],
        "updated_at": _strip(raw.get("updated_at")),
    }


def _profile_agent_sets(doc: dict | None) -> dict:
    agents = (doc or {}).get("agents")
    return agents if isinstance(agents, dict) else {}


def _agent_sets(doc: dict | None, agent_id: str, profile: dict) -> dict:
    if profile:
        doc = _profile_agent_sets(doc).get(agent_id)
    return _coerce_sets_doc(doc, agent_id)


async def _save_sets(
    key: str, original: dict | None, sets: dict, profile: dict
) -> None:
    if profile:
        sets = {
            **profile,
            "agents": {**_profile_agent_sets(original), sets["agent_id"]: sets},
            "updated_at": sets["updated_at"],
        }
    await put_item(LESSON_SETS_APP, key, **sets)


def _error_result(
    agent_id: str,
    dry_run: bool,
    error: str | None,
    *,
    outcomes: int = 0,
    counts: dict | None = None,
) -> dict:
    counts = counts or {}
    return {
        "agent_id": agent_id,
        "dry_run": dry_run,
        "changed": False,
        "added": [],
        "would_add": [],
        "outcomes": outcomes,
        "outcome_ids": [],
        "generated": counts.get("generated", 0),
        "skipped_duplicates": counts.get("skipped_duplicates", []),
        "rejected_no_provenance": counts.get("rejected_no_provenance", []),
        "skipped_cap": counts.get("skipped_cap", 0),
        "version": None,
        "error": error,
    }


def _dry_run_message(
    agent_id: str,
    would_add: list[dict],
    counts: dict,
    outcome_count: int,
) -> None:
    print(
        f"[dry-run] agent={agent_id}: would add {len(would_add)} lesson(s), "
        f"skipped duplicates={len(counts.get('skipped_duplicates', []))}, "
        f"rejected no provenance={len(counts.get('rejected_no_provenance', []))}, "
        f"outcomes={outcome_count}"
    )
    for lesson in would_add:
        print(
            f"[dry-run] + {lesson['text']} "
            f"(source_outcome_id={lesson['source_outcome_id']})"
        )


async def _digest_lessons_for_agent(
    agent_id: str,
    *,
    max_lessons: int = DEFAULT_DIGEST_LESSONS,
    dry_run: bool = False,
    profile_id: str | None = None,
) -> dict:
    agent_id = _normalize_agent_id(agent_id)
    _, profile = _profile_key(agent_id, profile_id)
    if not isinstance(max_lessons, int) or isinstance(max_lessons, bool):
        raise ValueError("max_lessons must be an integer")
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean")
    limit = min(max(0, max_lessons), MAX_DIGEST_LESSONS)

    try:
        outcomes = list(
            await list_outcomes(agent_id=agent_id, limit=MAX_DIGEST_OUTCOMES)
        )
    except Exception as exc:  # noqa: BLE001 — digest must fail soft
        logger.warning("agent lessons digest failed for %s: %s", agent_id, exc)
        return {**_error_result(agent_id, dry_run, "outcome read failed"), **profile}
    groups: dict[str, list] = {}
    for outcome in outcomes:
        groups.setdefault(_outcome_profile(outcome), []).append(outcome)
    if profile:
        name = profile["profile_id"]
        return await _digest_scope(agent_id, groups.get(name, []), limit, dry_run, name)
    if not any(groups):
        return await _digest_scope(agent_id, outcomes, limit, dry_run)

    profiles = {
        name: await _digest_scope(agent_id, rows, limit, dry_run, name)
        for name, rows in groups.items()
        if name
    }
    role = (
        await _digest_scope(agent_id, groups[""], limit, dry_run)
        if "" in groups
        else None
    )
    results = [*profiles.values(), *([role] if role is not None else [])]
    counts = {
        field: sum(item[field] for item in results)
        for field in ("outcomes", "generated", "skipped_cap")
    }
    combined = {
        field: [value for item in results for value in item[field]]
        for field in (
            "added",
            "would_add",
            "outcome_ids",
            "skipped_duplicates",
            "rejected_no_provenance",
        )
    }
    errors = [
        f"{item.get('profile_id', 'role')}: {item['error']}"
        for item in results
        if item["error"]
    ]
    return {
        **_error_result(agent_id, dry_run, "; ".join(errors) or None),
        **counts,
        **combined,
        "changed": any(item["changed"] for item in results),
        "profiles": profiles,
        "role": role,
    }


async def _digest_scope(
    agent_id: str,
    outcomes: list,
    limit: int,
    dry_run: bool,
    profile_id: str | None = None,
) -> dict:
    key, profile = _profile_key(agent_id, profile_id)

    def error_result(error: str | None, **kwargs) -> dict:
        return {
            **_error_result(agent_id, dry_run, error, outcomes=len(outcomes), **kwargs),
            **profile,
        }

    if not outcomes:
        result = error_result(None)
        result["skipped_reason"] = "no recent outcomes"
        if dry_run:
            _dry_run_message(key, [], {}, 0)
        return result

    try:
        lesson_doc = await get_item(AGENT_LESSONS_APP, key)
        existing_lessons = _coerce_lessons(lesson_doc, key)
    except Exception as exc:  # noqa: BLE001 — never overwrite on read failure
        logger.warning("agent lessons digest failed for %s: %s", key, exc)
        return error_result("lesson read failed")

    existing_texts = [
        lesson["text"] for lesson in existing_lessons if lesson.get("text")
    ]
    active_count = sum(
        1 for lesson in existing_lessons if lesson.get("status") == STATUS_ACTIVE
    )
    available = max(0, MAX_LESSONS - active_count)
    allowed = min(limit, available)

    try:
        accepted, counts = await generate_digest_lessons(
            agent_id, outcomes, existing_texts, allowed
        )
    except Exception as exc:  # noqa: BLE001 — model/parse failures leave lessons intact
        logger.warning("agent lessons digest failed for %s: %s", key, exc)
        return error_result(f"lesson generation failed: {exc}")

    if profile_id:
        by_id = {_strip(_outcome_field(outcome, "id")): outcome for outcome in outcomes}
        for lesson in accepted:
            source_id = lesson["source_outcome_id"]
            source_ids = lesson.get("source_outcome_ids") or [source_id]
            lesson.update(scope="profile", scope_id=profile_id, profile_id=profile_id)
            lesson["history"][0].update(scope="profile", scope_id=profile_id)
            lesson["provenance"]["outcome_ids"] = source_ids
            lesson["provenance"]["profile_id"] = profile_id
            for outcome_id in source_ids:
                outcome = by_id[outcome_id]
                details = _outcome_details(outcome)
                suggestion_id = (
                    _strip(_outcome_field(outcome, "suggestion_id"))
                    or _strip(details.get("suggestion_id"))
                    or (
                        _strip(_outcome_field(outcome, "source"))
                        if agent_id == "ux-designer"
                        and details.get("origin") == "admin-feedback"
                        else ""
                    )
                )
                if suggestion_id:
                    lesson["provenance"]["suggestion_id"] = suggestion_id
                    break
    if dry_run:
        _dry_run_message(key, accepted, counts, len(outcomes))
        result = error_result(None, counts=counts)
        result["would_add"] = accepted
        return result

    if not accepted:
        result = error_result(None, counts=counts)
        result["skipped_reason"] = "no new lessons"
        return result

    try:
        sets_doc = await get_item(LESSON_SETS_APP, key)
    except Exception as exc:  # noqa: BLE001 — never write without version history
        logger.warning("agent lessons digest failed for %s: %s", key, exc)
        return error_result("lesson sets read failed", counts=counts)
    sets = _agent_sets(sets_doc, agent_id, profile)
    versions = sets["versions"]
    new_version = max((item["version"] for item in versions), default=0) + 1
    previous_version = sets["current_version"]
    outcome_ids = sorted(
        {
            outcome_id
            for lesson in accepted
            for outcome_id in (
                lesson.get("source_outcome_ids") or [lesson["source_outcome_id"]]
            )
        }
    )
    now = _now()
    new_lessons = [*existing_lessons, *accepted]
    prior_snapshot = (
        [lesson for lesson in existing_lessons if lesson["agent_id"] == agent_id]
        if profile
        else existing_lessons
    )
    snapshot = {
        "version": new_version,
        "created_at": now,
        "previous_version": previous_version,
        "outcome_ids": outcome_ids,
        "lessons": deepcopy([*prior_snapshot, *accepted]),
        "previous_lessons": deepcopy(prior_snapshot),
        "source": "digest",
    }
    updated_sets = {
        **sets,
        "current_version": new_version,
        "versions": [*versions, snapshot],
        "updated_at": now,
    }
    persisted_lessons = False
    try:
        await put_item(
            AGENT_LESSONS_APP,
            key,
            agent_id=key,
            lessons=new_lessons,
            updated_at=now,
        )
        persisted_lessons = True
        await _save_sets(key, sets_doc, updated_sets, profile)
    except Exception as exc:  # noqa: BLE001 — fail soft, keep prior lessons
        logger.warning("agent lessons digest failed for %s: %s", key, exc)
        if persisted_lessons:
            try:
                await put_item(
                    AGENT_LESSONS_APP,
                    key,
                    agent_id=key,
                    lessons=existing_lessons,
                    updated_at=now,
                )
            except Exception as restore_exc:  # noqa: BLE001
                logger.warning(
                    "could not restore agent lessons for %s: %s", key, restore_exc
                )
        return error_result(f"lesson save failed: {exc}", counts=counts)

    logger.info(
        "agent lessons digest wrote %d lesson(s) for %s version %d",
        len(accepted),
        key,
        new_version,
    )
    return {
        "agent_id": agent_id,
        **profile,
        "dry_run": False,
        "changed": True,
        "added": accepted,
        "would_add": [],
        "outcomes": len(outcomes),
        "outcome_ids": outcome_ids,
        "generated": counts["generated"],
        "skipped_duplicates": counts["skipped_duplicates"],
        "rejected_no_provenance": counts["rejected_no_provenance"],
        "skipped_cap": counts["skipped_cap"],
        "version": new_version,
        "lessons": new_lessons,
        "error": None,
    }


async def digest_lessons_for_agent(
    agent_id: str,
    max_lessons: int = DEFAULT_DIGEST_LESSONS,
    dry_run: bool = False,
    profile_id: str | None = None,
) -> dict:
    """Run a digest and publish metrics/digest-state (dry-run skips state)."""
    result = await _digest_lessons_for_agent(
        agent_id,
        max_lessons=max_lessons,
        dry_run=dry_run,
        **({"profile_id": profile_id} if profile_id is not None else {}),
    )
    if not dry_run and result.get("agent_id"):
        try:
            from agent_self_improvement import record_digest_run

            await record_digest_run(
                result["agent_id"],
                "success" if result.get("error") is None else "failed",
                changed=bool(result.get("changed")),
                error=result.get("error"),
            )
        except Exception as exc:  # noqa: BLE001 — telemetry must never break digest
            logger.warning(
                "could not record digest run for %s: %s",
                result.get("agent_id"),
                exc,
            )
    return result


async def list_lesson_sets(agent_id: str, *, profile_id: str | None = None) -> dict:
    agent_id = _normalize_agent_id(agent_id)
    key, profile = _profile_key(agent_id, profile_id)
    doc = await get_item(LESSON_SETS_APP, key)
    sets = _agent_sets(doc, agent_id, profile)
    return {
        "agent_id": agent_id,
        **profile,
        "current_version": sets["current_version"],
        "versions": sets["versions"],
        "rollbacks": sets["rollbacks"],
    }


async def rollback_lessons(
    agent_id: str,
    version: int | None = None,
    *,
    dry_run: bool = False,
    profile_id: str | None = None,
) -> dict:
    """Restore a previous lesson set snapshot (defaults to the previous set)."""
    agent_id = _normalize_agent_id(agent_id)
    key, profile = _profile_key(agent_id, profile_id)
    identity = {"agent_id": agent_id, **profile}
    if version is not None and (
        isinstance(version, bool) or not isinstance(version, int)
    ):
        raise ValueError("version must be an integer")
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean")
    try:
        sets_doc = await get_item(LESSON_SETS_APP, key)
    except Exception as exc:  # noqa: BLE001 — fail soft
        logger.warning("agent lessons rollback failed for %s: %s", key, exc)
        return {
            **identity,
            "dry_run": dry_run,
            "changed": False,
            "error": "lesson sets read failed",
        }
    sets = _agent_sets(sets_doc, agent_id, profile)
    versions = sets["versions"]
    if not versions:
        raise LessonSetNotFoundError("no lesson sets to roll back")

    current_version = sets["current_version"]
    if version is not None:
        record = next((item for item in versions if item["version"] == version), None)
        if record is None:
            raise LessonSetNotFoundError(f"lesson set version {version} not found")
        to_version = version
        target_lessons = deepcopy(record["lessons"])
    else:
        current_record = next(
            (item for item in versions if item["version"] == current_version),
            versions[-1],
        )
        previous_version = current_record.get("previous_version", 0)
        snapshot = next(
            (item for item in versions if item["version"] == previous_version), None
        )
        to_version = previous_version
        target_lessons = deepcopy(
            snapshot["lessons"]
            if snapshot is not None
            else current_record.get("previous_lessons", [])
        )

    try:
        current_doc = await get_item(AGENT_LESSONS_APP, key)
        current_lessons = _coerce_lessons(current_doc, key)
    except Exception as exc:  # noqa: BLE001 — fail soft
        logger.warning("agent lessons rollback failed for %s: %s", key, exc)
        return {
            **identity,
            "dry_run": dry_run,
            "changed": False,
            "error": "lesson read failed",
        }

    if profile:
        target_lessons = [
            *(lesson for lesson in current_lessons if lesson["agent_id"] != agent_id),
            *target_lessons,
        ]

    if dry_run:
        print(
            f"[dry-run] agent={key}: would restore lesson set version {to_version} "
            f"({len(target_lessons)} lesson(s))"
        )
        return {
            **identity,
            "dry_run": True,
            "changed": False,
            "from_version": current_version,
            "to_version": to_version,
            "would_restore": target_lessons,
            "error": None,
        }

    now = _now()
    persisted = False
    try:
        await put_item(
            AGENT_LESSONS_APP,
            key,
            agent_id=key,
            lessons=target_lessons,
            updated_at=now,
        )
        persisted = True
        rollbacks = [
            *sets["rollbacks"],
            {
                "from_version": current_version,
                "to_version": to_version,
                "at": now,
            },
        ]
        await _save_sets(
            key,
            sets_doc,
            {
                **sets,
                "current_version": to_version,
                "rollbacks": rollbacks,
                "updated_at": now,
            },
            profile,
        )
    except Exception as exc:  # noqa: BLE001 — fail soft, preserve current lessons
        logger.warning("agent lessons rollback failed for %s: %s", key, exc)
        if persisted:
            try:
                await put_item(
                    AGENT_LESSONS_APP,
                    key,
                    agent_id=key,
                    lessons=current_lessons,
                    updated_at=now,
                )
            except Exception as restore_exc:  # noqa: BLE001
                logger.warning(
                    "could not restore agent lessons for %s: %s", key, restore_exc
                )
        return {
            **identity,
            "dry_run": False,
            "changed": False,
            "error": "lesson rollback failed",
        }
    return {
        **identity,
        "dry_run": False,
        "changed": True,
        "from_version": current_version,
        "to_version": to_version,
        "lessons": target_lessons,
        "error": None,
    }


async def run_lessons_digests(
    agents: list[str] | None = None,
    *,
    max_lessons: int = DEFAULT_DIGEST_LESSONS,
    dry_run: bool = False,
) -> dict:
    """Scheduled per-agent runner: digest each agent independently, fail soft."""
    if agents is None:
        try:
            recent = list(await list_outcomes(limit=MAX_DIGEST_OUTCOMES * 4))
        except Exception as exc:  # noqa: BLE001 — fail soft
            logger.warning("agent lessons digest run failed to list outcomes: %s", exc)
            result = {
                "processed": 0,
                "changed": 0,
                "dry_run": dry_run,
                "agents": [],
                "error": "outcome read failed",
            }
            if not dry_run:
                try:
                    from agent_self_improvement import record_digest_job_run

                    await record_digest_job_run(
                        "failed", processed=0, changed=0, error=result["error"]
                    )
                except Exception as record_exc:  # noqa: BLE001
                    logger.warning("could not record digest job run: %s", record_exc)
            return result
        names = sorted(
            {_strip(_outcome_field(outcome, "agent_id")) for outcome in recent} - {""}
        )
    else:
        if not isinstance(agents, list):
            raise ValueError("agents must be a list")
        names = []
        for value in agents:
            key = _strip(value)
            if key and key not in names:
                names.append(key)

    results = []
    for name in names:
        try:
            result = await digest_lessons_for_agent(
                name, max_lessons=max_lessons, dry_run=dry_run
            )
        except Exception as exc:  # noqa: BLE001 — one agent must not stop others
            logger.warning("agent lessons digest failed for %s: %s", name, exc)
            result = _error_result(name, dry_run, str(exc))
        results.append(result)
    result = {
        "processed": len(results),
        "changed": sum(1 for item in results if item.get("changed")),
        "dry_run": dry_run,
        "agents": results,
        "error": None,
    }
    if not dry_run:
        try:
            from agent_self_improvement import record_digest_job_run

            await record_digest_job_run(
                "success" if result["error"] is None else "failed",
                processed=result["processed"],
                changed=result["changed"],
                error=result["error"],
            )
        except Exception as exc:  # noqa: BLE001 — telemetry must never break digest
            logger.warning("could not record digest job run: %s", exc)
    return result


# Compatibility aliases for callers using shorter/longer names.
DIGEST_AGENT_LESSONS = DEFAULT_DIGEST_LESSONS
digest_agent_lessons = digest_lessons_for_agent
digest_lessons = digest_lessons_for_agent
run_agent_lessons_digest = run_lessons_digests
rollback_previous_lesson_set = rollback_lessons
restore_lesson_set = rollback_lessons
