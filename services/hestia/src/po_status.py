"""Capture status and UX suggestion lifecycle backing the PO dashboard panel."""

import logging
import uuid
from datetime import datetime, timezone
from json import JSONDecodeError

import httpx
from agent_outcomes import SIGNAL_ACCEPTED, SIGNAL_REJECTED
from agent_outcomes import record_feedback_outcome as record_outcome
from athena_client import UpstreamError
from clio_client import put_item
from config import settings
from fail_soft import fail_soft_call

from shared.correlation import correlation_headers
from shared.profiles import DEFAULT_STORY_PROFILE, STORY_PROFILES

logger = logging.getLogger(__name__)
CAPTURE_STATUS_APP = "capture-status"
UX_SUGGESTIONS_APP = "ux-suggestions"
DEFAULT_SUGGESTION_LIMIT = 5
MAX_SUGGESTION_LIMIT = 25
STATUS_OPEN = "open"
STATUS_ACCEPTED = "accepted"
STATUS_DISMISSED = "dismissed"
SEVERITY_PRIORITIES = {"high": 2, "medium": 3, "low": 4}
_STOPWORDS = {
    "about",
    "after",
    "again",
    "also",
    "and",
    "are",
    "because",
    "before",
    "being",
    "between",
    "but",
    "can",
    "could",
    "from",
    "have",
    "into",
    "more",
    "only",
    "other",
    "that",
    "the",
    "their",
    "there",
    "these",
    "this",
    "those",
    "through",
    "under",
    "was",
    "were",
    "what",
    "when",
    "where",
    "which",
    "with",
    "would",
    "your",
}


class SuggestionNotFoundError(LookupError):
    """Raised when a UX suggestion id does not exist."""


class SuggestionStateError(RuntimeError):
    """Raised when a verdict conflicts with the stored UX suggestion status."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clio_payload(resp: httpx.Response, operation: str) -> dict:
    if resp.status_code != 200:
        logger.error("%s returned %s: %s", operation, resp.status_code, resp.text[:300])
        raise UpstreamError(f"{operation} returned {resp.status_code}")
    try:
        payload = resp.json()
    except ValueError as exc:
        raise UpstreamError(f"{operation} returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise UpstreamError(f"{operation} returned an invalid payload")
    return payload


async def _scan_app(app: str) -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    operation = f"clio scan {app}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                json={
                    "filter_expression": "#app = :app_val",
                    "expression_attr_names": {"#app": "app"},
                    "expression_attr_values": {":app_val": app},
                    "limit": 200,
                },
                headers=correlation_headers(),
            )
    except httpx.HTTPError as exc:
        logger.error("%s failed: %s", operation, exc)
        raise UpstreamError(f"{operation} failed: {exc}") from exc
    items = _clio_payload(resp, operation).get("items", [])
    return items if isinstance(items, list) else []


async def get_item(app: str, id_: str) -> dict | None:
    """Unlike the shared Clio lookup, distinguish a missing item from failure."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{app}"
    operation = f"clio get {app}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url, params={"id": id_}, headers=correlation_headers()
            )
    except httpx.HTTPError as exc:
        raise UpstreamError(f"{operation} failed: {exc}") from exc
    if resp.status_code == 404:
        return None
    item = _clio_payload(resp, operation).get("item")
    if not isinstance(item, dict):
        raise UpstreamError(f"{operation} returned an invalid item")
    return item


def _nonneg_int(value: object) -> int:
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return value if type(value) is int and value >= 0 else 0


def _priority(value: object, default: int) -> int:
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    return max(1, min(4, value)) if type(value) is int else default


def _capture_state(last_run: object, last_success: object, failures: int) -> str:
    if failures > 0:
        return "failed"
    if last_run and last_success and str(last_success) >= str(last_run):
        return "ok"
    return "warning" if last_run else "unknown"


def normalize_capture_status(item: dict) -> dict:
    source = str(item.get("source") or item.get("id") or "unknown").strip() or "unknown"
    last_run = item.get("last_run") or None
    last_success = item.get("last_success") or None
    failures = _nonneg_int(item.get("failures", item.get("failed")))
    return {
        "source": source,
        "last_run": last_run,
        "last_success": last_success,
        "items_captured": _nonneg_int(item.get("items_captured", item.get("captured"))),
        "failures": failures,
        "status": _capture_state(last_run, last_success, failures),
    }


async def list_capture_status() -> list[dict]:
    items = await _scan_app(CAPTURE_STATUS_APP)
    return sorted(
        (normalize_capture_status(item) for item in items if isinstance(item, dict)),
        key=lambda item: (item["source"].casefold(), item["source"]),
    )


def normalize_ux_suggestion(item: dict) -> dict:
    profile = str(item.get("profile") or "").strip()
    severity = str(item.get("severity") or "").strip().lower()
    if severity not in SEVERITY_PRIORITIES:
        severity = "medium"
    status = str(item.get("status") or "").strip().lower()
    status = {"pending": STATUS_OPEN, "consumed": STATUS_ACCEPTED}.get(status, status)
    if status not in {STATUS_OPEN, STATUS_ACCEPTED, STATUS_DISMISSED}:
        status = STATUS_OPEN
    evidence = item.get("evidence_screenshot_ids")
    if isinstance(evidence, str):
        evidence = [evidence]
    raw_verification = item.get("verification")
    verification = dict(raw_verification) if isinstance(raw_verification, dict) else {}
    verdict = (
        str(
            item.get("verification_status")
            or verification.get("verdict")
            or verification.get("status")
            or ""
        )
        .strip()
        .lower()
    )
    if verdict not in {"verified", "not_landed", "inconclusive", "pending"}:
        verdict = ""
    verification_evidence = (
        item.get("verification_evidence_capture_ids")
        or verification.get("evidence_capture_ids")
        or []
    )
    if isinstance(verification_evidence, str):
        verification_evidence = [verification_evidence]
    verification_evidence = (
        list(
            dict.fromkeys(
                str(value).strip()
                for value in verification_evidence
                if value and str(value).strip()
            )
        )
        if isinstance(verification_evidence, list)
        else []
    )
    baseline_id = str(
        item.get("verification_baseline_capture_id")
        or verification.get("baseline_capture_id")
        or ""
    ).strip()
    post_id = str(
        item.get("verification_post_capture_id")
        or verification.get("post_capture_id")
        or ""
    ).strip()
    reason = str(
        item.get("verification_reason") or verification.get("reason") or ""
    ).strip()
    story_id = str(
        item.get("verification_story_id") or verification.get("story_id") or ""
    ).strip()
    verified_at = str(
        item.get("verification_updated_at") or verification.get("updated_at") or ""
    ).strip()
    if verdict:
        verification = {
            **verification,
            "verdict": verdict,
            "status": verdict,
            "evidence_capture_ids": verification_evidence,
            "baseline_capture_id": baseline_id,
            "post_capture_id": post_id,
            "reason": reason,
            "story_id": story_id,
            "updated_at": verified_at,
        }
    return {
        "id": str(item.get("id") or "").strip(),
        "title": str(item.get("title") or "").strip() or "Untitled UX suggestion",
        "description": str(item.get("description") or ""),
        "profile": profile if profile in STORY_PROFILES else DEFAULT_STORY_PROFILE,
        "screen": str(item.get("screen") or ""),
        "viewport": str(item.get("viewport") or ""),
        "severity": severity,
        "evidence_screenshot_ids": (
            list(
                dict.fromkeys(
                    str(value).strip()
                    for value in evidence
                    if value and str(value).strip()
                )
            )
            if isinstance(evidence, list)
            else []
        ),
        "component": str(item.get("component") or ""),
        "standard": str(item.get("standard") or ""),
        "priority": _priority(item.get("priority"), SEVERITY_PRIORITIES[severity]),
        "source": str(item.get("source") or "").strip() or "UX Designer",
        "status": status,
        "reason": (
            str(item.get("reason") or item.get("dismissal_reason") or "").strip()
            if status == STATUS_DISMISSED
            else ""
        ),
        "created_at": str(item.get("created_at") or ""),
        "updated_at": str(item.get("updated_at") or ""),
        "created_identifier": str(item.get("created_identifier") or "").strip() or None,
        "created_url": str(item.get("created_url") or item.get("url") or "").strip()
        or None,
        "accepted_by": str(item.get("accepted_by") or ""),
        "accepted_at": str(item.get("accepted_at") or item.get("consumed_at") or ""),
        "dismissed_by": str(item.get("dismissed_by") or ""),
        "dismissed_at": str(item.get("dismissed_at") or ""),
        "verification_status": verdict,
        "verified": verdict == "verified",
        "verification": verification if verdict else {},
        "verification_evidence_capture_ids": verification_evidence,
        "verification_baseline_capture_id": baseline_id,
        "verification_post_capture_id": post_id,
        "verification_reason": reason,
        "verification_story_id": story_id,
        "verification_updated_at": verified_at,
    }


def _normalize_title(title: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else " " for char in title)
    return " ".join(cleaned.split())


def is_duplicate_title(title: str, existing: list[dict]) -> bool:
    normalized = _normalize_title(title)
    candidate_words = {
        word for word in normalized.split() if len(word) > 2 and word not in _STOPWORDS
    }

    for item in existing:
        backlog_title = _normalize_title(str(item.get("title") or ""))
        if normalized == backlog_title:
            return True

        backlog_words = {
            word
            for word in backlog_title.split()
            if len(word) > 2 and word not in _STOPWORDS
        }
        if (
            candidate_words
            and len(candidate_words & backlog_words) / len(candidate_words) >= 0.6
        ):
            return True

    return False


async def create_ux_suggestion(
    title: str,
    description: str = "",
    profile: str = DEFAULT_STORY_PROFILE,
    screen: str = "",
    viewport: str = "",
    severity: str = "medium",
    evidence_screenshot_ids: list[str] | None = None,
    priority: int | None = None,
    source: str = "UX Designer",
    component: str = "",
    standard: str = "",
    suggestion_id: str | None = None,
) -> dict:
    if not isinstance(title, str) or not title.strip():
        raise ValueError("suggestion title is required")
    if profile not in STORY_PROFILES:
        raise ValueError(
            f"unknown profile '{profile}' (allowed: {', '.join(STORY_PROFILES)})"
        )
    now = _now()
    suggestion = normalize_ux_suggestion(
        {
            "id": (suggestion_id or "").strip() or f"ux-{uuid.uuid4().hex[:12]}",
            "title": title,
            "description": description,
            "profile": profile,
            "screen": screen,
            "viewport": viewport,
            "severity": severity,
            "evidence_screenshot_ids": evidence_screenshot_ids,
            "priority": priority,
            "source": source,
            "component": component,
            "standard": standard,
            "status": STATUS_OPEN,
            "created_at": now,
            "updated_at": now,
        }
    )
    await _put_suggestion(suggestion["id"], suggestion)
    return suggestion


async def _put_suggestion(suggestion_id: str, item: dict, **updates) -> None:
    fields = {key: value for key, value in item.items() if key not in ("app", "id")}
    await put_item(UX_SUGGESTIONS_APP, suggestion_id, **(fields | updates))


async def record_suggestion_verification(
    suggestion_id: str,
    *,
    verdict: str = "",
    reason: str = "",
    evidence_capture_ids: list[str] | None = None,
    baseline_capture_id: str = "",
    post_capture_id: str = "",
    story_id: str = "",
    status: str | None = None,
    updated_at: str | None = None,
) -> dict:
    """Persist post-ship verification evidence and verdict on a UX suggestion."""
    allowed = {"verified", "not_landed", "inconclusive", "pending", ""}
    verdict = (verdict or "").strip().lower()
    if verdict not in allowed:
        raise ValueError(f"invalid verification verdict: {verdict}")
    status_value = (status or verdict).strip().lower()
    if status_value not in allowed:
        raise ValueError(f"invalid verification status: {status_value}")
    item = await _get_suggestion(suggestion_id)
    now = updated_at or _now()
    captures = list(
        dict.fromkeys(
            str(value).strip() for value in (evidence_capture_ids or []) if value
        )
    )
    verification = {
        "verdict": verdict,
        "status": status_value,
        "evidence_capture_ids": captures,
        "baseline_capture_id": baseline_capture_id.strip(),
        "post_capture_id": post_capture_id.strip(),
        "reason": reason.strip(),
        "story_id": story_id.strip(),
        "updated_at": now,
    }
    updates = {
        "verification": verification,
        "verification_status": status_value,
        "verified": verdict == "verified",
        "verification_evidence_capture_ids": captures,
        "verification_baseline_capture_id": baseline_capture_id.strip(),
        "verification_post_capture_id": post_capture_id.strip(),
        "verification_reason": reason.strip(),
        "verification_story_id": story_id.strip(),
        "verification_updated_at": now,
        "updated_at": now,
    }
    await _put_suggestion(suggestion_id, item, **updates)
    if status_value == "not_landed":
        suggestion = normalize_ux_suggestion(item)
        if suggestion["verification_status"] != "not_landed":
            from ux_guardrails import observe_not_landed

            await fail_soft_call(
                observe_not_landed, suggestion["profile"], level=logging.WARNING
            )
    return normalize_ux_suggestion({**item, "id": suggestion_id, **updates})


def _clamp_limit(limit: int | str | None) -> int:
    try:
        value = int(limit) if limit is not None else DEFAULT_SUGGESTION_LIMIT
    except (TypeError, ValueError):
        value = DEFAULT_SUGGESTION_LIMIT
    return max(1, min(MAX_SUGGESTION_LIMIT, value))


async def list_suggestions(
    status: str | None = STATUS_OPEN, profile: str | None = None
) -> list[dict]:
    status = (status or "").strip().casefold()
    if status in ("", "all", "any"):
        status = None
    if profile is not None:
        profile = profile.strip().casefold()
    items = await _scan_app(UX_SUGGESTIONS_APP)
    normalized = (
        normalize_ux_suggestion(item) for item in items if isinstance(item, dict)
    )
    suggestions = sorted(
        (
            item
            for item in normalized
            if item["id"]
            and (status is None or item["status"] == status)
            and (profile is None or item["profile"].casefold() == profile)
        ),
        key=lambda item: item["id"],
    )
    suggestions.sort(key=lambda item: item["created_at"], reverse=True)
    suggestions.sort(key=lambda item: item["priority"])
    return suggestions


async def list_ux_suggestions(
    limit: int | str | None = DEFAULT_SUGGESTION_LIMIT,
    *,
    status: str | None = STATUS_OPEN,
    profile: str | None = None,
) -> list[dict]:
    suggestions = await list_suggestions(status=status, profile=profile)
    return suggestions[: _clamp_limit(limit)]


async def _get_suggestion(suggestion_id: str) -> dict:
    item = await get_item(UX_SUGGESTIONS_APP, suggestion_id)
    if item is None:
        raise SuggestionNotFoundError("UX suggestion not found")
    return item


async def accept_ux_suggestion(
    suggestion_id: str, accepted_by: str = "", actor: str = ""
) -> dict:
    item = await _get_suggestion(suggestion_id)
    suggestion = normalize_ux_suggestion(item)
    if suggestion["status"] == STATUS_DISMISSED:
        raise SuggestionStateError("UX suggestion is already dismissed")
    if suggestion["status"] == STATUS_ACCEPTED and suggestion["created_identifier"]:
        return {
            "identifier": suggestion["created_identifier"],
            "url": suggestion["created_url"],
            "suggestion_id": suggestion_id,
        }

    description = suggestion["description"].strip()
    attribution = f"Suggested by {suggestion['source']}"
    description = f"{description}\n\n{attribution}" if description else attribution

    from po import create_story

    created = await create_story(
        suggestion["title"],
        description,
        suggestion["priority"],
        profile=suggestion["profile"],
    )
    identifier = str(created.get("identifier") or "").strip()
    if not identifier:
        raise UpstreamError("story creation returned no identifier")

    url = created.get("url") or None
    now = _now()
    await _put_suggestion(
        suggestion_id,
        item,
        status=STATUS_ACCEPTED,
        accepted_by=accepted_by.strip() or actor.strip() or "admin",
        accepted_at=now,
        updated_at=now,
        created_identifier=identifier,
        created_url=url,
        url=url,
    )
    await _observe_decision(suggestion["profile"], STATUS_ACCEPTED)
    await fail_soft_call(
        record_outcome,
        "ux-designer",
        suggestion_id,
        SIGNAL_ACCEPTED,
        suggestion["title"],
        profile=suggestion["profile"],
        message=f"could not record agent outcome for {suggestion_id}",
        level=logging.WARNING,
    )
    logger.info("created story %s from UX suggestion %s", identifier, suggestion_id)
    return {
        "identifier": identifier,
        "url": url,
        "suggestion_id": suggestion_id,
    }


async def dismiss_ux_suggestion(
    suggestion_id: str, reason: str = "", dismissed_by: str = "", actor: str = ""
) -> dict:
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("dismissal reason is required")
    item = await _get_suggestion(suggestion_id)
    suggestion = normalize_ux_suggestion(item)
    if suggestion["status"] == STATUS_ACCEPTED:
        raise SuggestionStateError("UX suggestion is already accepted")
    if suggestion["status"] == STATUS_OPEN:
        now = _now()
        updates = {
            "status": STATUS_DISMISSED,
            "reason": reason,
            "dismissed_by": dismissed_by.strip() or actor.strip() or "admin",
            "dismissed_at": now,
            "updated_at": now,
        }
        try:
            await _put_suggestion(suggestion_id, item, **updates)
        except (httpx.HTTPError, JSONDecodeError) as exc:
            raise UpstreamError("could not dismiss UX suggestion in Clio") from exc
        suggestion.update(updates)
        await _observe_decision(suggestion["profile"], STATUS_DISMISSED)

    await fail_soft_call(
        record_outcome,
        "ux-designer",
        suggestion_id,
        SIGNAL_REJECTED,
        suggestion["title"],
        profile=suggestion["profile"],
        message=f"could not record agent outcome for {suggestion_id}",
        level=logging.WARNING,
    )
    return suggestion


async def _observe_decision(profile: str, status: str) -> None:
    from ux_guardrails import observe_ux_suggestion_decision

    await fail_soft_call(
        observe_ux_suggestion_decision, profile, status, level=logging.WARNING
    )


create_suggestion = create_ux_suggestion
create_story_from_ux_suggestion = accept_suggestion = accept_ux_suggestion
dismiss_suggestion = dismiss_ux_suggestion
normalize_suggestion = normalize_ux_suggestion
