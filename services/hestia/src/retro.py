"""Daily retro aggregation and auth guard (scaffold for COM-2242; extended by COM-2237/2238)."""

import asyncio
import hmac
import logging
import os
import re
import statistics
from collections.abc import Mapping
from datetime import date, datetime, timezone
from itertools import chain
from typing import Any, Awaitable, Callable, Iterable

import mnemosyne_client
import post_ship_verification
import scope_profiles
from config import settings
from delivery_outcomes import capture_lifecycle_outcomes, capture_retro_digest
from fail_soft import fail_soft_call

from shared.issue_activity import extract_verbatim_bullets
from shared.profiles import profile_label
from shared.qa_evidence import QAResult, evidence_present, tally_qa_results

logger = logging.getLogger(__name__)

RETRO_LABEL = "retro:daily"
RETRO_ARCHIVED_STATE = "Archived"
_GROOMED_FIELDS = ("grooming_completed_at", "groomed_at", "grooming_completed")
_COMPLETED_FIELDS = ("completed_at", "done_at", "completed")


class RetroAuthError(PermissionError):
    """Raised when HESTIA_API_KEY is missing or invalid."""


def validate_api_key(api_key: str | None) -> str:
    """Validate a provided key against either configured Hestia key."""
    candidates = [
        key for key in (os.environ.get("HESTIA_API_KEY"), settings.api_key) if key
    ]
    if not api_key or not any(
        hmac.compare_digest(api_key.encode(), candidate.encode())
        for candidate in candidates
    ):
        raise RetroAuthError("Missing or invalid HESTIA_API_KEY")
    return api_key


def _iso_day(value: Any) -> str | None:
    if isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        value = value.date()
    return value.isoformat() if isinstance(value, date) else None


def issues_changed_on(issues: Iterable[Any], day: Any) -> list[str]:
    """Return issue identifiers with a lifecycle or QA timestamp on day."""
    target_day = _iso_day(day)
    if target_day is None:
        return []
    fields = (
        "created_at",
        "started_at",
        "completed_at",
        "grooming_started_at",
        "grooming_completed_at",
        "qa_reviewed_at",
    )
    return [
        identifier
        for issue in issues
        if isinstance(issue, Mapping)
        and isinstance(identifier := issue.get("identifier"), str)
        and identifier
        and any(_iso_day(issue.get(field)) == target_day for field in fields)
    ]


def _issue_key(identifier: Any) -> object:
    return identifier if isinstance(identifier, (str, int)) and identifier else object()


def _parse_iso_timestamp(value: Any) -> datetime | None:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value
    return None


def _pair_duration_seconds(start: Any, end: Any) -> float | None:
    started = _parse_iso_timestamp(start)
    completed = _parse_iso_timestamp(end)
    if started is None or completed is None:
        return None
    try:
        return (completed - started).total_seconds()
    except TypeError:
        return None


def _duration_summary(values: list[float]) -> dict[str, float | None]:
    if len(values) < 2:
        return {"median": None, "mean": None}
    return {"median": statistics.median(values), "mean": statistics.mean(values)}


def compute_duration_stats(
    records: Iterable[Any] = (),
    *,
    grooming_pairs: Iterable[tuple[Any, Any]] | None = None,
    cycle_pairs: Iterable[tuple[Any, Any]] | None = None,
) -> dict[str, Any]:
    """Return median and mean grooming/cycle durations from ISO timestamp pairs.

    Accepts issue records with grooming_started_at/grooming_completed_at and
    started_at/completed_at fields, or explicit grooming_pairs/cycle_pairs.
    Pairs with missing or unparseable endpoints are skipped. Empty or
    single-sample sets yield None without raising.
    """
    grooming_durations: list[float] = []
    cycle_durations: list[float] = []

    if grooming_pairs is not None:
        for pair in grooming_pairs:
            if isinstance(pair, (tuple, list)) and len(pair) == 2:
                duration = _pair_duration_seconds(pair[0], pair[1])
                if duration is not None:
                    grooming_durations.append(duration)
    if cycle_pairs is not None:
        for pair in cycle_pairs:
            if isinstance(pair, (tuple, list)) and len(pair) == 2:
                duration = _pair_duration_seconds(pair[0], pair[1])
                if duration is not None:
                    cycle_durations.append(duration)

    if grooming_pairs is None and cycle_pairs is None:
        for record in records or ():
            if not isinstance(record, Mapping):
                continue
            duration = _pair_duration_seconds(
                record.get("grooming_started_at"), record.get("grooming_completed_at")
            )
            if duration is not None:
                grooming_durations.append(duration)
            duration = _pair_duration_seconds(
                record.get("started_at"), record.get("completed_at")
            )
            if duration is not None:
                cycle_durations.append(duration)

    grooming = _duration_summary(grooming_durations)
    cycle = _duration_summary(cycle_durations)
    return {
        "grooming": grooming,
        "cycle": cycle,
        "grooming_median": grooming["median"],
        "grooming_mean": grooming["mean"],
        "cycle_median": cycle["median"],
        "cycle_mean": cycle["mean"],
    }


duration_statistics = compute_duration_stats
duration_stats = compute_duration_stats


def _lane_from_label_values(value: Any) -> str | None:
    """Extract a lane name from an ``agent:<lane>`` label or label list."""
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set)):
        values = [item for item in value if isinstance(item, str)]
    else:
        return None
    for item in values:
        normalized = item.strip()
        if normalized.startswith("agent:"):
            lane = normalized.split(":", 1)[1].strip()
            if lane:
                return lane
    return None


def _lane_from_event(event: Mapping[str, Any]) -> str | None:
    """Extract a lane assignment from a persisted history/lane transition event."""
    field = str(event.get("field") or "").strip().lower()
    if field in {"label", "labels"}:
        return _lane_from_label_values(
            event.get("new_value")
        ) or _lane_from_label_values(event.get("old_value"))
    if field in {"lane", "agent_lane", "agent", "assigned_lane"}:
        value = event.get("new_value")
        if isinstance(value, str) and value.strip():
            raw = value.strip()
            if raw.startswith("agent:"):
                raw = raw.split(":", 1)[1].strip()
            return raw or None
    return None


def compute_lane_throughput(
    issues: Iterable[Any] = (),
    history: Iterable[Any] = (),
    day: str | date | None = None,
    *,
    timestamps: Iterable[Any] = (),
) -> dict[str, int]:
    """Count completed stories per agent lane label for the given day.

    A story's lane comes from its persisted ``agent:<lane>`` label, falling
    back to a persisted lane/label history transition, then agent attribution
    fields, and finally the unlabelled ``homelab`` lane. Only stories
    completed on ``day`` (via completed timestamp fields or history events)
    are counted.
    """
    target_day = _iso_day(day)
    if target_day is None:
        return {}
    completed: dict[object, Mapping[str, Any]] = {}
    for record in chain(issues, timestamps):
        if not isinstance(record, Mapping):
            continue
        key = _issue_key(record.get("identifier"))
        if any(
            _iso_day(record.get(field)) == target_day for field in _COMPLETED_FIELDS
        ):
            completed[key] = record

    lane_by_key: dict[object, str] = {}
    issue_by_key: dict[object, Mapping[str, Any]] = {}
    for record in chain(issues, timestamps):
        if not isinstance(record, Mapping):
            continue
        key = _issue_key(record.get("identifier"))
        if key in completed:
            issue_by_key.setdefault(key, record)
        lane = _lane_from_label_values(record.get("labels"))
        if lane:
            lane_by_key[key] = lane

    for event in history:
        if not isinstance(event, Mapping):
            continue
        identifier = event.get("issue_id") or event.get("identifier")
        key = _issue_key(identifier)
        lane = _lane_from_event(event)
        if lane:
            lane_by_key[key] = lane
        field = event.get("field")
        new_value = event.get("new_value")
        is_completed = field in _COMPLETED_FIELDS
        event_at = next(
            (
                value
                for name in ("at", "created_at", "timestamp")
                if (value := event.get(name)) not in (None, "")
            ),
            None,
        )
        if event_at is None and is_completed:
            event_at = new_value
        if _iso_day(event_at) != target_day:
            continue
        if field == "state":
            is_completed = new_value == "Done"
        if is_completed:
            completed.setdefault(key, {"identifier": identifier})

    counts: dict[str, int] = {}
    for key, record in completed.items():
        issue = issue_by_key.get(key, record)
        lane = lane_by_key.get(key)
        if not lane and isinstance(issue, Mapping):
            for field in ("finished_by_agent", "picked_by_agent"):
                value = issue.get(field)
                if isinstance(value, str) and value.strip():
                    lane = value.strip()
                    break
        lane = lane or "homelab"
        counts[lane] = counts.get(lane, 0) + 1
    return dict(sorted(counts.items()))


lane_throughput = compute_lane_throughput


def _qa_evidence_url(value: Any) -> str | None:
    """Return the persisted evidence URL string from a QA evidence field."""
    if isinstance(value, str):
        return value or None
    if isinstance(value, (list, tuple)):
        candidates = [item for item in value if isinstance(item, str) and item]
        for item in candidates:
            if evidence_present(item):
                return item
        return candidates[0] if candidates else None
    return None


def _story_id_in(text: str) -> bool:
    return bool(re.search(r"\b[A-Z][A-Z0-9]*-\d+\b", text))


def _cite(identifier: Any, text: str) -> str | None:
    if _story_id_in(text):
        return text
    if isinstance(identifier, str) and identifier.strip():
        return f"{identifier}: {text}"
    return None


def _record_indicates_rework(record: Mapping[str, Any]) -> bool:
    if record.get("reopened"):
        return True
    for field in ("reopen_count", "reopened_count"):
        value = record.get(field)
        if type(value) in (int, float) and value > 0:
            return True
    for field in (
        "qa_cycles",
        "qa_cycle_count",
        "qa_review_count",
        "qa_rounds",
        "qa_round_count",
    ):
        value = record.get(field)
        if isinstance(value, list):
            value = len(value)
        if type(value) in (int, float) and value > 1:
            return True
    return False


def build_retro_report(
    issues: Iterable[Any] = (),
    history: Iterable[Any] = (),
    comments: Iterable[Any] = (),
    day: str | date | None = None,
    *,
    timestamps: Iterable[Any] = (),
) -> dict[str, Any]:
    """Count unique groomed and completed issues for the given day without I/O.

    Report lifecycle and QA metrics alongside verbatim comments and findings.
    Emit "no data" when there is no citable source text.
    """
    target_day = _iso_day(day)
    issues, timestamps, history = tuple(issues), tuple(timestamps), tuple(history)
    groomed: set[object] = set()
    completed: set[object] = set()
    reworked: set[object] = set()
    priority_keys: set[object] = set()
    priority_mix: dict[str, int] = {}
    grooming_pairs: dict[object, tuple[Any, Any]] = {}
    cycle_pairs: dict[object, tuple[Any, Any]] = {}
    qa_results: list[dict[str, Any]] = []
    qa_seen_ids: set[str] = set()
    verdict_by_id: dict[str, str] = {}
    qa_text: list[tuple[str | None, str, str]] = []
    for record in chain(issues, timestamps):
        if not isinstance(record, Mapping):
            continue
        record_id = record.get("identifier")
        identifier = record_id or record.get("issue_id") or record.get("story_id")
        count_key = _issue_key(record_id)
        key = count_key if identifier == record_id else _issue_key(identifier)
        if target_day is not None:
            if any(
                _iso_day(record.get(field)) == target_day for field in _GROOMED_FIELDS
            ):
                groomed.add(count_key)
            if any(
                _iso_day(record.get(field)) == target_day for field in _COMPLETED_FIELDS
            ):
                completed.add(count_key)
        if key not in priority_keys:
            priority_keys.add(key)
            priority = record.get("priority")
            if (
                isinstance(priority, int)
                and not isinstance(priority, bool)
                and 0 <= priority <= 4
            ):
                priority = f"P{priority}"
            elif isinstance(priority, str):
                priority = priority.strip().upper()
            if isinstance(priority, str) and priority in {"P0", "P1", "P2", "P3", "P4"}:
                priority_mix[priority] = priority_mix.get(priority, 0) + 1
        for pairs, start_field, end_field in (
            (grooming_pairs, "grooming_started_at", "grooming_completed_at"),
            (cycle_pairs, "started_at", "completed_at"),
        ):
            start, end = record.get(start_field), record.get(end_field)
            if (
                key not in pairs
                and (target_day is None or _iso_day(end) == target_day)
                and _pair_duration_seconds(start, end) is not None
            ):
                pairs[key] = (start, end)
        if _record_indicates_rework(record):
            reworked.add(key)

        reviewed_day = _iso_day(record.get("qa_reviewed_at"))
        if target_day and reviewed_day and reviewed_day != target_day:
            continue
        qa_identifier = str(identifier) if identifier else None
        verdict = record.get("qa_verdict", record.get("status"))
        normalized_verdict = verdict.strip().lower() if isinstance(verdict, str) else ""
        if normalized_verdict:
            reviewer = record.get("qa_reviewer") or record.get("reviewer")
            evidence_url = _qa_evidence_url(
                record.get("qa_evidence", record.get("evidence"))
            )
            if not qa_identifier or qa_identifier not in qa_seen_ids:
                if qa_identifier:
                    qa_seen_ids.add(qa_identifier)
                qa_results.append(
                    QAResult(
                        identifier=qa_identifier,
                        status=verdict,
                        qa_verdict=verdict,
                        reviewer=reviewer,
                        qa_reviewer=reviewer,
                        evidence_url=evidence_url,
                    ).model_dump()
                )
            if qa_identifier:
                verdict_by_id[qa_identifier] = normalized_verdict
        text = next(
            (
                value
                for field in (
                    "qa_findings",
                    "qa_verdict_text",
                    "qa_summary",
                    "qa_note",
                    "qa_comment",
                )
                if isinstance(value := record.get(field), str) and value.strip()
            ),
            None,
        )
        raw_verdict = record.get("qa_verdict")
        if text is None and isinstance(raw_verdict, str):
            if raw_verdict.strip().lower() not in {
                "",
                "pass",
                "passed",
                "fail",
                "failed",
                "pass:",
                "fail:",
            }:
                text = raw_verdict
        if text is not None:
            qa_text.append((qa_identifier, text, normalized_verdict))

    qa_history_counts: dict[object, int] = {}
    for event in history:
        if not isinstance(event, Mapping):
            continue
        field = event.get("field")
        new_value = event.get("new_value")
        is_groomed = field in _GROOMED_FIELDS
        is_completed = field in _COMPLETED_FIELDS
        event_at = next(
            (
                value
                for name in ("at", "created_at", "timestamp")
                if (value := event.get(name)) not in (None, "")
            ),
            None,
        )
        if event_at is None and (is_groomed or is_completed):
            event_at = new_value
        if target_day is not None and _iso_day(event_at) != target_day:
            continue
        history_id = event.get("issue_id") or event.get("identifier")
        is_qa = field in ("qa_verdict", "qa_review", "qa_status")
        if (
            is_qa
            and isinstance(new_value, str)
            and (verdict := new_value.strip().lower())
        ):
            identifier = history_id or event.get("story_id")
            qa_identifier = str(identifier) if identifier else None
            if not qa_identifier or qa_identifier not in qa_seen_ids:
                verdict = {"passed": "pass", "failed": "fail"}.get(verdict, verdict)
                reviewer = (
                    event.get("actor")
                    or event.get("qa_reviewer")
                    or event.get("reviewer")
                )
                qa_results.append(
                    QAResult(
                        identifier=qa_identifier,
                        status=verdict,
                        qa_verdict=verdict,
                        reviewer=reviewer,
                        qa_reviewer=reviewer,
                        evidence_url=_qa_evidence_url(
                            event.get("qa_evidence") or event.get("evidence")
                        ),
                    ).model_dump()
                )
                if qa_identifier:
                    qa_seen_ids.add(qa_identifier)
                    verdict_by_id[qa_identifier] = verdict

        if target_day is None:
            continue
        if field == "state":
            is_groomed = (
                event.get("old_value") == "Grooming"
                and isinstance(new_value, str)
                and new_value not in ("", "Grooming")
            )
            is_completed = new_value == "Done"
        key = _issue_key(history_id)
        if is_groomed:
            groomed.add(key)
        if is_completed:
            completed.add(key)
        old_value = event.get("old_value")
        if field == "state" and (
            old_value in ("In Review", "Done", "Canceled", "Archived", "Duplicate")
            and new_value != old_value
            and new_value
            in (
                "Backlog",
                "Todo",
                "Pending",
                "Grooming",
                "Ready",
                "In Progress",
                "In Review",
                "Blocked",
            )
        ):
            reworked.add(key)
        if is_qa:
            qa_history_counts[key] = qa_history_counts.get(key, 0) + 1
            if qa_history_counts[key] > 1:
                reworked.add(key)

    bullets: dict[str, dict[str, None]] = {"went_well": {}, "went_wrong": {}}
    for comment in comments:
        if not isinstance(comment, Mapping):
            continue
        identifier = (
            comment.get("issue_id")
            or comment.get("identifier")
            or comment.get("story_id")
        )
        body = comment.get("body") or comment.get("text") or comment.get("message")
        if not isinstance(body, str) or not body.strip():
            continue
        comment_day = next(
            (
                value
                for field in ("created_at", "at", "timestamp")
                if (value := _iso_day(comment.get(field))) is not None
            ),
            None,
        )
        if target_day and comment_day and comment_day != target_day:
            continue
        sections = extract_verbatim_bullets(body)
        if not any(sections.values()):
            verdict = (
                verdict_by_id.get(identifier, "") if isinstance(identifier, str) else ""
            )
            lower_body = body.lower()
            wrong = (
                verdict.startswith(("fail", "reject"))
                or "went wrong" in lower_body
                or "failed" in lower_body
            )
            sections["went_wrong" if wrong else "went_well"].append(body)
        for section, items in sections.items():
            for text in items:
                if text.strip() and (bullet := _cite(identifier, text)) is not None:
                    bullets[section][bullet] = None

    for identifier, text, verdict in qa_text:
        if (bullet := _cite(identifier, text)) is None:
            continue
        if any(word in verdict for word in ("fail", "reject")):
            wrong = True
        elif any(word in verdict for word in ("pass", "approve")):
            wrong = False
        else:
            wrong = any(
                word in text.lower() for word in ("fail", "error", "bug", "missing")
            )
        bullets["went_wrong" if wrong else "went_well"][bullet] = None

    stats = compute_duration_stats(
        grooming_pairs=grooming_pairs.values(), cycle_pairs=cycle_pairs.values()
    )
    qa_pass, qa_fail = tally_qa_results(qa_results)
    went_well, went_wrong = list(bullets["went_well"]), list(bullets["went_wrong"])
    no_source_text = not went_well and not went_wrong
    no_data = not groomed and not completed
    return {
        "day": target_day,
        "groomed": len(groomed),
        "completed": len(completed),
        "no_data": no_data,
        "line": "no data" if no_source_text else "",
        "went_well": went_well,
        "went_wrong": went_wrong,
        **stats,
        "median_grooming_duration": stats["grooming_median"],
        "mean_grooming_duration": stats["grooming_mean"],
        "median_cycle_duration": stats["cycle_median"],
        "mean_cycle_duration": stats["cycle_mean"],
        "qa_pass": qa_pass,
        "qa_fail": qa_fail,
        "qa_results": qa_results,
        "qa_reviewer_present": sum(bool(e.get("reviewer_present")) for e in qa_results),
        "qa_evidence_present": sum(bool(e.get("evidence_present")) for e in qa_results),
        "rework": len(reworked),
        "rework_count": len(reworked),
        "lane_throughput": compute_lane_throughput(
            issues=issues, history=history, day=target_day, timestamps=timestamps
        ),
        "priority_mix": priority_mix,
    }


async def run_retro_daily(
    *,
    api_key: str | None = None,
    day: str | None = None,
    fetch_issues: Callable[[], Awaitable[list[Any]]] | None = None,
    fetch_history: Callable[[], Awaitable[list[Any]]] | None = None,
    fetch_comments: Callable[[], Awaitable[list[Any]]] | None = None,
) -> dict[str, Any]:
    """Validate the Hestia key before fetching data for the daily retro."""
    validate_api_key(api_key)
    if day is None:
        day = date.today().isoformat()
    if fetch_issues is None:
        fetch_issues = mnemosyne_client.get_backlog
    issues = await fetch_issues()
    identifiers = issues_changed_on(issues, day)
    if fetch_history is not None:
        history = await fetch_history()
    else:
        history = (
            await mnemosyne_client.get_issue_history(identifiers=identifiers)
            if identifiers
            else []
        )
    if fetch_comments is not None:
        comments = await fetch_comments()
    else:
        comments = (
            await mnemosyne_client.get_issue_comments(identifiers=identifiers)
            if identifiers
            else []
        )
    report = build_retro_report(issues, history, comments, day)
    if fetch_history is None:
        known = set(identifiers)
        extra_identifiers = [
            identifier
            for issue in issues
            if isinstance(issue, Mapping)
            and isinstance(identifier := issue.get("identifier"), str)
            and identifier
            and identifier not in known
            and _iso_day(issue.get("updated_at")) == day
        ]
        if extra_identifiers:
            extra = await fail_soft_call(
                asyncio.wait_for,
                mnemosyne_client.get_issue_history(identifiers=extra_identifiers),
                0.5,
                logger=logger,
                message="Could not read additional lifecycle history",
                level=logging.WARNING,
            )
            history = [*history, *(extra or [])]
    await capture_lifecycle_outcomes(issues, history, day=day)
    await capture_retro_digest(report)
    # Catch UX stories completed outside the PO hooks and retry pending checks.
    from story_states import normalize_state
    from ux_story_generator import is_ux_story

    for issue in issues:
        if not isinstance(issue, Mapping) or not is_ux_story(dict(issue)):
            continue
        if normalize_state(issue.get("state")) != "Done":
            continue
        identifier = issue.get("identifier")
        if isinstance(identifier, str) and identifier:
            await post_ship_verification.capture_story_completion(
                identifier, story=dict(issue)
            )
    await post_ship_verification.capture_reconcile_pending()
    return report


def retro_title(day: date) -> str:
    """Return the per-day retrospective story title."""
    return f"Retro — {day.isoformat()}"


def find_daily_retro_story(issues: list[dict], day: date) -> dict | None:
    """Return the existing retro story for day, or None."""
    title = retro_title(day)
    for issue in issues:
        labels = issue.get("labels") or []
        if issue.get("title") == title and RETRO_LABEL in labels:
            return issue
    return None


async def publish_daily_retro(
    day: date, description: str, profile: str | None = None
) -> dict:
    """Create or update the per-day retro story without duplicating it."""
    issues = await mnemosyne_client.get_backlog()
    existing = find_daily_retro_story(issues, day)
    if existing is None:
        archived = await mnemosyne_client.get_backlog(
            state=RETRO_ARCHIVED_STATE, label=RETRO_LABEL
        )
        existing = find_daily_retro_story(archived, day)
    if existing is not None:
        identifier = existing["identifier"]
        await mnemosyne_client.update_issue(identifier, description=description)
        try:
            await mnemosyne_client.add_comment(
                identifier, f"Retro update for {day.isoformat()}"
            )
        except Exception as exc:
            logger.error("retro story comment failed for %s: %s", identifier, exc)
        await mnemosyne_client.update_state(identifier, RETRO_ARCHIVED_STATE)
        logger.info("retro story updated for %s: %s", day.isoformat(), identifier)
        return {"action": "updated", "identifier": identifier}

    requested_profile = profile.strip() if isinstance(profile, str) else ""
    resolved_profile = (
        requested_profile or await scope_profiles.get_active_story_profile()
    )
    created = await mnemosyne_client.create_issue(
        retro_title(day),
        description=description,
        labels=[profile_label(resolved_profile)],
    )
    identifier = created["identifier"]
    await mnemosyne_client.add_label(identifier, RETRO_LABEL)
    try:
        await mnemosyne_client.add_comment(
            identifier, f"Retro generated for {day.isoformat()}"
        )
    except Exception as exc:
        logger.error("retro story comment failed for %s: %s", identifier, exc)
    await mnemosyne_client.update_state(identifier, RETRO_ARCHIVED_STATE)
    logger.info("retro story created for %s: %s", day.isoformat(), identifier)
    return {"action": "created", "identifier": identifier}
