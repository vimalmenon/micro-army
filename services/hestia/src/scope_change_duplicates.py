"""Resolve flagged scope change request pairs with a governance audit trail."""

import logging
from datetime import datetime, timezone

from athena_client import UpstreamError
from clio_client import put_item
from scope_audit import record_duplicate_flag_resolution
from scope_change_request import CHANGE_REQUESTS_APP, get_change_request
from scope_change_sla import normalize_status, with_sla_clock

logger = logging.getLogger(__name__)

DECISION_DISMISSED = "dismissed"
DECISION_MERGED = "merged"
_OPEN_TARGET_STATUSES = {"Draft", "Submitted", "Under Review"}


class DuplicateFlagNotFoundError(ValueError):
    pass


class DuplicateFlagConflictError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_decision(decision: str) -> str:
    value = decision.strip().lower()
    if value in {"dismiss", "dismissed", "false_positive", "false positive"}:
        return DECISION_DISMISSED
    if value in {"merge", "merged"}:
        return DECISION_MERGED
    raise ValueError("decision must be dismiss or merge")


def _merge_unique_entries(primary: list, secondary: list) -> list[str]:
    merged = [
        entry.strip() for entry in primary if isinstance(entry, str) and entry.strip()
    ]
    seen = {entry.casefold() for entry in merged}
    for entry in secondary:
        if not isinstance(entry, str) or not (value := entry.strip()):
            continue
        key = value.casefold()
        if key not in seen:
            merged.append(value)
            seen.add(key)
    return merged


def _find_candidate(request: dict, candidate_request_id: str) -> dict | None:
    return next(
        (
            item
            for item in (request.get("duplicate_candidates") or [])
            if isinstance(item, dict) and item.get("request_id") == candidate_request_id
        ),
        None,
    )


def _already_resolved(request: dict, candidate_request_id: str) -> bool:
    return any(
        isinstance(item, dict)
        and item.get("candidate_request_id") == candidate_request_id
        for item in (request.get("duplicate_resolutions") or [])
    )


async def _persist_fields(request_id: str, fields: dict) -> None:
    await put_item(CHANGE_REQUESTS_APP, request_id, **fields)


async def resolve_duplicate_flag(
    request_id: str,
    candidate_request_id: str,
    decision: str,
    actor: str = "admin",
    reason: str = "",
) -> dict:
    request_id, candidate_request_id = request_id.strip(), candidate_request_id.strip()
    if not request_id or not candidate_request_id:
        raise ValueError("request_id and candidate_request_id are required")
    if request_id == candidate_request_id:
        raise ValueError("cannot resolve a duplicate flag against itself")

    decision = normalize_decision(decision)
    actor = (actor or "admin").strip() or "admin"
    reason = str(reason or "").strip()
    request = await get_change_request(request_id, include_sla=False)
    if request is None:
        raise UpstreamError("change request not found")
    if _already_resolved(request, candidate_request_id):
        raise DuplicateFlagConflictError(
            f"duplicate flag with {candidate_request_id} is already resolved"
        )
    if _find_candidate(request, candidate_request_id) is None:
        raise DuplicateFlagNotFoundError(
            f"duplicate flag with {candidate_request_id} not found on {request_id}"
        )

    target = None
    merged_into = candidate_request_id if decision == DECISION_MERGED else None
    if merged_into is not None:
        target = await get_change_request(merged_into, include_sla=False)
        if target is None:
            raise UpstreamError(f"candidate change request {merged_into} not found")
        target_status = normalize_status(str(target.get("status") or ""))
        if target_status not in _OPEN_TARGET_STATUSES:
            raise DuplicateFlagConflictError(
                f"cannot merge into {merged_into} with status {target_status or 'Unknown'}"
            )

    now = _now()
    try:
        audit = await record_duplicate_flag_resolution(
            actor=actor,
            request_id=request_id,
            candidate_request_id=candidate_request_id,
            decision=decision,
            reason=reason,
            merged_into=merged_into,
        )
    except Exception as exc:
        logger.exception(
            "duplicate flag audit failed for %s/%s", request_id, candidate_request_id
        )
        raise UpstreamError(
            "failed to record duplicate flag decision in governance audit log"
        ) from exc

    audit_event_id = audit.get("id", "")
    resolution = {
        "candidate_request_id": candidate_request_id,
        "decision": decision,
        "actor": actor,
        "reason": reason,
        "decided_at": now,
        "merged_into": merged_into,
        "audit_event_id": audit_event_id,
    }
    source_fields = {k: v for k, v in request.items() if k not in {"app", "id"}}
    source_fields.update(
        updated_at=now,
        duplicate_candidates=[
            item
            for item in (request.get("duplicate_candidates") or [])
            if not (
                isinstance(item, dict)
                and item.get("request_id") == candidate_request_id
            )
        ],
        duplicate_resolutions=[
            dict(item)
            for item in (request.get("duplicate_resolutions") or [])
            if isinstance(item, dict)
        ]
        + [resolution],
    )
    target_fields = None
    if target is not None:
        target_fields = {k: v for k, v in target.items() if k not in {"app", "id"}}
        target_resolutions = [
            dict(item)
            for item in (target.get("duplicate_resolutions") or [])
            if isinstance(item, dict)
        ]
        if not _already_resolved(target, request_id):
            target_resolutions.append(
                {**resolution, "candidate_request_id": request_id}
            )
        target_fields.update(
            proposed_in_scope=_merge_unique_entries(
                target.get("proposed_in_scope") or [],
                request.get("proposed_in_scope") or [],
            ),
            proposed_out_of_scope=_merge_unique_entries(
                target.get("proposed_out_of_scope") or [],
                request.get("proposed_out_of_scope") or [],
            ),
            proposed_scope_text=(
                str(target.get("proposed_scope_text") or "").strip()
                or str(request.get("proposed_scope_text") or "")
            ),
            merged_requests=[
                dict(item)
                for item in (target.get("merged_requests") or [])
                if isinstance(item, dict)
            ]
            + [
                {
                    "request_id": request_id,
                    "requested_by": str(request.get("requested_by") or ""),
                    "note": str(request.get("note") or ""),
                    "merged_at": now,
                    "merged_by": actor,
                }
            ],
            duplicate_candidates=[
                item
                for item in (target.get("duplicate_candidates") or [])
                if isinstance(item, dict) and item.get("request_id") != request_id
            ],
            duplicate_resolutions=target_resolutions,
            updated_at=now,
        )
        source_fields.update(
            status="Withdrawn",
            resolution=decision,
            merged_into=merged_into,
            merged_at=now,
            status_changed_at=now,
        )

    try:
        # shortcut: separate writes can partially apply; switch when Clio supports transactions.
        if target_fields is not None:
            await _persist_fields(candidate_request_id, target_fields)
        await _persist_fields(request_id, source_fields)
    except Exception as exc:
        logger.exception(
            "duplicate flag write failed for %s/%s", request_id, candidate_request_id
        )
        raise UpstreamError("failed to persist duplicate flag resolution") from exc

    logger.info(
        "duplicate flag %s: %s vs %s by %s",
        decision,
        request_id,
        candidate_request_id,
        actor,
    )
    return {
        "request": with_sla_clock({"id": request_id, **source_fields}),
        "resolution": resolution,
        "audit_event_id": audit_event_id,
        "candidate_request": (
            with_sla_clock({"id": candidate_request_id, **target_fields})
            if target_fields is not None
            else None
        ),
    }
