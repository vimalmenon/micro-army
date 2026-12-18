"""Proposal-only allocation planning for the Business Oracle scope profiles."""

import logging
import random
import uuid
from datetime import datetime, timedelta, timezone

from clio_client import put_item, query_items
from issue_client import get_backlog
from po import get_focus
from scope_audit import ALLOCATION_AUDIT_APP
from scope_profiles import (
    ALLOCATION_NAMES,
    _validate_allocations,
    get_allocations,
    set_allocations,
)
from story_states import OPEN_STATES

logger = logging.getLogger(__name__)

PROPOSALS_APP = "scope-allocation-proposals"
UNTOUCHED_DAYS_DEFAULT = 14
CREATED_WINDOW_DAYS_DEFAULT = 30
WEBSITE_LABELS = {
    "admin": "admin.completeautomate.com",
    "completeautomate": "completeautomate.com",
    "vimalmenon": "vimalmenon.com",
}


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def attribute_profile(story: dict) -> str | None:
    """Return the profile attributed to a story, or None for neutral work."""
    title = story.get("title", "")
    if isinstance(title, str):
        lowered_title = title.casefold()
        for profile in ALLOCATION_NAMES:
            if lowered_title.startswith(f"[{profile}]"):
                return profile

    labels = story.get("labels", [])
    matched = {
        profile
        for profile, website in WEBSITE_LABELS.items()
        if any(
            isinstance(label, str) and label.casefold() == website for label in labels
        )
    }
    return next(iter(matched)) if len(matched) == 1 else None


def _is_epic(story: dict, parent_ids: set[str]) -> bool:
    return (
        story.get("identifier") in parent_ids
        or any(
            isinstance(label, str) and label.casefold() in {"epic", "split-epic"}
            for label in (story.get("labels") or [])
        )
        or any(
            isinstance(value, str) and value.casefold() == "epic"
            for value in (story.get("type"), story.get("kind"))
        )
    )


async def compute_signals(
    backlog: list[dict],
    now: datetime | None = None,
    untouched_days: int = UNTOUCHED_DAYS_DEFAULT,
    *,
    created_window_days: int = CREATED_WINDOW_DAYS_DEFAULT,
) -> dict:
    """Count open, top-level, non-epic stories per profile and unattributed.

    The created window defaults to 30 days and includes its cutoff instant.
    Stories with missing or invalid creation timestamps are silently skipped.
    Within the window, unstarted stories strictly older than the untouched
    cutoff count as untouched.
    """
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    current_time = current_time.astimezone(timezone.utc)
    untouched_cutoff = current_time - timedelta(days=untouched_days)
    created_cutoff = current_time - timedelta(days=created_window_days)
    parent_ids = {
        parent for story in backlog if isinstance(parent := story.get("parent"), str)
    }
    signals = {
        profile: {"open_volume": 0, "untouched_count": 0}
        for profile in ALLOCATION_NAMES
    }
    signals["unattributed"] = 0

    for story in backlog:
        if (
            story.get("state") not in OPEN_STATES
            or story.get("parent") is not None
            or _is_epic(story, parent_ids)
        ):
            continue
        created_at = _parse_timestamp(story.get("created_at"))
        if created_at is None or created_at < created_cutoff:
            continue
        profile = attribute_profile(story)
        if profile is None:
            signals["unattributed"] += 1
        else:
            signals[profile]["open_volume"] += 1
            if not story.get("started_at") and created_at < untouched_cutoff:
                signals[profile]["untouched_count"] += 1
    return signals


def _pick_tied(names: list[str], rng: random.Random) -> str:
    choices = list(names)
    rng.shuffle(choices)
    return choices[0]


def _pressures(signals: dict, focus: str | None) -> dict[str, int]:
    pressures = {
        profile: signals.get(profile, {}).get("open_volume", 0)
        + signals.get(profile, {}).get("untouched_count", 0)
        for profile in ALLOCATION_NAMES
    }
    if isinstance(focus, str):
        lowered_focus = focus.casefold()
        for profile in ALLOCATION_NAMES:
            if profile in lowered_focus:
                pressures[profile] += 1
    return pressures


def propose_allocations(
    current: dict,
    signals: dict,
    focus: str | None = None,
    rng: random.Random | None = None,
) -> dict | None:
    """Return one guarded allocation proposal, or None for no-op."""
    random_source = rng or random.Random(0)
    pressures = _pressures(signals, focus)
    base_pressures = {
        profile: signals.get(profile, {}).get("open_volume", 0)
        + signals.get(profile, {}).get("untouched_count", 0)
        for profile in ALLOCATION_NAMES
    }
    if len(set(base_pressures.values())) == 1:
        return None

    highest = max(pressures.values())
    lowest = min(pressures.values())
    recipient = _pick_tied(
        [profile for profile in ALLOCATION_NAMES if pressures[profile] == highest],
        random_source,
    )
    donors = [
        profile
        for profile in ALLOCATION_NAMES
        if pressures[profile] == lowest and profile != recipient
    ]
    if not donors:
        return None
    donor = _pick_tied(donors, random_source)
    step = min(5, current[donor] - 10)
    if step <= 0:
        return None

    proposed = dict(current)
    proposed[recipient] += step
    proposed[donor] -= step
    try:
        return _validate_allocations(proposed, current=current)
    except ValueError:
        return None


def _proposal_rationale(proposed: dict, current: dict, focus: str | None) -> str:
    recipient = next(
        name for name in ALLOCATION_NAMES if proposed[name] > current[name]
    )
    donor = next(name for name in ALLOCATION_NAMES if proposed[name] < current[name])
    rationale = (
        f"Transfer {proposed[recipient] - current[recipient]} points from "
        f"{donor} to {recipient} based on backlog pressure"
    )
    if focus:
        rationale += f" and focus {focus!r}"
    return rationale + "."


async def record_proposal(
    proposed: dict,
    current: dict,
    rationale: str,
    signal_snapshot: dict,
) -> dict:
    """Persist a pending allocation proposal without applying it."""
    proposal_id = f"proposal-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": proposal_id,
        "status": "pending",
        "proposed": proposed,
        "current": current,
        "rationale": rationale,
        "signal_snapshot": signal_snapshot,
        "actor": "allocation-job",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await put_item(
        PROPOSALS_APP,
        proposal_id,
        status=doc["status"],
        proposed=doc["proposed"],
        current=doc["current"],
        rationale=doc["rationale"],
        signal_snapshot=doc["signal_snapshot"],
        actor=doc["actor"],
        created_at=doc["created_at"],
    )
    logger.info("allocation proposal written: %s", proposal_id)
    return doc


async def record_audit_note(
    note: str,
    current: dict,
    signal_snapshot: dict,
) -> dict:
    """Persist a proposal skip/no-op note to the allocation audit log."""
    note_id = f"proposal-skip-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": note_id,
        "kind": "proposal-skip",
        "note": note,
        "current": current,
        "signal_snapshot": signal_snapshot,
        "actor": "allocation-job",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await put_item(
        ALLOCATION_AUDIT_APP,
        note_id,
        kind=doc["kind"],
        note=doc["note"],
        current=doc["current"],
        signal_snapshot=doc["signal_snapshot"],
        actor=doc["actor"],
        created_at=doc["created_at"],
    )
    logger.info("allocation proposal skip written: %s", note_id)
    return doc


async def list_proposals(status: str | None = None) -> list[dict]:
    """List allocation proposals, optionally filtered by status."""
    proposals = [
        {
            "id": item.get("id"),
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
        }
        for item in await query_items(PROPOSALS_APP)
    ]
    if status is not None:
        proposals = [
            proposal for proposal in proposals if proposal.get("status") == status
        ]
    return proposals


async def run_proposal_job(
    rng: random.Random | None = None,
    untouched_days: int = UNTOUCHED_DAYS_DEFAULT,
) -> dict:
    """Compute and persist one proposal, never applying an allocation."""
    current = await get_allocations()
    try:
        backlog = await get_backlog()
    except Exception as exc:
        logger.error("allocation job could not read the Linear backlog: %s", exc)
        backlog = []

    signals = await compute_signals(backlog, untouched_days=untouched_days)
    try:
        focus = await get_focus()
    except Exception as exc:
        logger.error("allocation job could not read focus: %s", exc)
        focus = None

    proposed = propose_allocations(current, signals, focus=focus, rng=rng)
    if proposed is None:
        note = (
            "No allocation improvement proposed: backlog pressure is flat or guarded."
        )
        await record_audit_note(note, current, signals)
        return {
            "status": "skipped",
            "note": note,
            "current": current,
            "signal_snapshot": signals,
        }

    rationale = _proposal_rationale(proposed, current, focus)
    proposal = await record_proposal(proposed, current, rationale, signals)
    return {
        "status": "proposed",
        "proposal_id": proposal["id"],
        "proposed": proposed,
        "current": current,
        "rationale": rationale,
        "signal_snapshot": signals,
    }


async def _get_proposal(proposal_id: str) -> dict:
    for proposal in await list_proposals():
        if proposal.get("id") == proposal_id:
            return proposal
    raise ValueError(f"proposal {proposal_id} not found")


async def mark_proposal_status(proposal_id: str, status: str) -> dict:
    proposal = await _get_proposal(proposal_id)
    updated = {
        **proposal,
        "status": status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await put_item(
        PROPOSALS_APP,
        proposal_id,
        **{key: value for key, value in updated.items() if key != "id"},
    )
    logger.info("allocation proposal %s -> %s", proposal_id, status)
    return updated


async def apply_proposal(proposal_id: str) -> dict:
    proposal = await _get_proposal(proposal_id)
    if proposal.get("status") != "pending":
        raise ValueError(f"proposal {proposal_id} is not pending")
    try:
        proposed = {name: int(proposal["proposed"][name]) for name in ALLOCATION_NAMES}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"proposal {proposal_id} has a malformed proposed map"
        ) from exc
    await set_allocations(proposed, actor="admin")
    return await mark_proposal_status(proposal_id, "applied")


async def reject_proposal(proposal_id: str) -> dict:
    proposal = await _get_proposal(proposal_id)
    if proposal.get("status") != "pending":
        raise ValueError(f"proposal {proposal_id} is not pending")
    return await mark_proposal_status(proposal_id, "rejected")
