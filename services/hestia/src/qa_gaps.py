"""QA gap identification, register persistence and human triage (COM-55).

The QA scanner records gaps in the ``qa-gaps`` Clio app only. It never
auto-files stories: the product owner triages the register by accepting or
dismissing each finding with an optional note.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from clio_client import put_item, query_items
from qa_gap_models import QaGap
from readiness import story_acceptance_criteria
from story_structure import has_real_acceptance_criteria

logger = logging.getLogger(__name__)

GAP_REGISTER_APP = "qa-gaps"
GAP_SCAN_STATE_APP = "qa-gap-scan-state"
GAP_SCAN_STATE_ID = "last-scan"
QA_BUSINESS_LOGIC_APP = "qa-business-logic"

CATEGORIES = (
    "missing_acceptance_criteria",
    "undocumented_business_flow",
    "untested_edge_case",
    "business_logic_mismatch",
)
VALID_SEVERITIES = {"low", "medium", "high"}
VALID_STATUSES = {"open", "accepted", "dismissed"}
VALID_TRIAGE_ACTIONS = {"accept": "accepted", "dismiss": "dismissed", "reopen": "open"}
TERMINAL_STORY_STATES = {"done", "canceled", "cancelled", "duplicate", "archived"}
EDGE_CASE_TERMS = (
    "error",
    "edge",
    "empty",
    "invalid",
    "timeout",
    "retry",
    "boundary",
    "overflow",
    "null",
    "missing",
    "duplicate",
    "concurrent",
    "expired",
    "unauthorized",
    "forbidden",
    "offline",
    "zero",
    "limit",
    "failure",
    "failed",
)


class QaGapNotFoundError(Exception):
    """Raised when a gap id is not present in the gap register."""


class QaGapValidationError(ValueError):
    """Raised when a triage action or note is invalid."""


def _now(now: datetime | None = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(now: datetime | None = None) -> str:
    return _now(now).isoformat()


def fingerprint(category: str, subject_id: str, title: str) -> str:
    raw = f"{category}:{subject_id.strip()}:{title.strip().casefold()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _finding(
    *,
    category: str,
    title: str,
    description: str = "",
    evidence: str = "",
    severity: str = "medium",
    subject_type: str = "",
    subject_id: str = "",
) -> dict[str, Any]:
    if category not in CATEGORIES:
        raise QaGapValidationError(f"unknown gap category: {category}")
    if severity not in VALID_SEVERITIES:
        severity = "medium"
    subject_id = subject_id.strip()
    title = title.strip()
    return {
        "category": category,
        "severity": severity,
        "title": title,
        "description": description.strip(),
        "evidence": evidence.strip(),
        "subject_type": subject_type.strip(),
        "subject_id": subject_id,
        "fingerprint": fingerprint(category, subject_id, title),
    }


def _has_test_plan(story: dict[str, Any]) -> bool:
    specs = story.get("specs") if isinstance(story.get("specs"), dict) else {}
    if _strip(specs.get("test_notes")):
        return True
    description = str(story.get("description") or "").lower()
    return (
        "## test plan" in description
        or "\ntest plan" in description
        or "testable" in description
    )


def _edge_terms(story: dict[str, Any]) -> list[str]:
    haystack = " ".join(
        [
            str(story.get("title") or ""),
            str(story.get("description") or ""),
            str(story_acceptance_criteria(story, story.get("specs")) or ""),
        ]
    ).lower()
    return sorted({term for term in EDGE_CASE_TERMS if term in haystack})


def scan_story_gaps(stories: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag missing acceptance criteria and untested edge-case stories."""
    findings: list[dict[str, Any]] = []
    for story in stories:
        if not isinstance(story, dict):
            continue
        identifier = _strip(story.get("identifier") or story.get("id"))
        state = _strip(story.get("state") or story.get("status"))
        if not identifier or state.lower() in TERMINAL_STORY_STATES:
            continue
        title = _strip(story.get("title")) or identifier
        criteria = story_acceptance_criteria(story, story.get("specs"))
        if not has_real_acceptance_criteria(criteria):
            findings.append(
                _finding(
                    category="missing_acceptance_criteria",
                    severity="medium",
                    title=f"Story {identifier} is missing acceptance criteria",
                    description=(
                        f"Story {identifier} ({title}) has no real acceptance criteria in its "
                        "description or specs. Add testable acceptance criteria so QA can verify it."
                    ),
                    evidence=f"state={state or 'unknown'}",
                    subject_type="story",
                    subject_id=identifier,
                )
            )
            continue
        edge_terms = _edge_terms(story)
        if edge_terms and not _has_test_plan(story):
            findings.append(
                _finding(
                    category="untested_edge_case",
                    severity="medium",
                    title=f"Story {identifier} has untested edge cases",
                    description=(
                        f"Story {identifier} ({title}) mentions edge-case terms "
                        f"({', '.join(edge_terms)}) but has no test plan or test notes."
                    ),
                    evidence=f"edge_terms={', '.join(edge_terms)}",
                    subject_type="story",
                    subject_id=identifier,
                )
            )
    return findings


async def detect_missing_acceptance_and_edge_gaps() -> list[dict[str, Any]]:
    import po

    stories = await po.get_backlog(compact=True)
    return scan_story_gaps(stories or [])


async def detect_undocumented_business_flows(
    catalog: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Flag live features that expose flows/routes but have no wiki documentation."""
    if catalog is None:
        import feature_catalog

        catalog = await feature_catalog.build_feature_catalog()
    findings: list[dict[str, Any]] = []
    for entry in catalog or []:
        if not isinstance(entry, dict):
            continue
        status = _strip(entry.get("status")).lower()
        if status in {"archived", "deprecated", "hidden"}:
            continue
        key = _strip(entry.get("key")) or _strip(entry.get("name"))
        if not key:
            continue
        routes = entry.get("routes") or []
        endpoints = entry.get("api_endpoints") or []
        if not routes and not endpoints:
            continue
        if _strip(entry.get("docs_title")):
            continue
        name = _strip(entry.get("name")) or key
        surface = ", ".join(
            [*(str(route) for route in routes), *(str(ep) for ep in endpoints)]
        )
        findings.append(
            _finding(
                category="undocumented_business_flow",
                severity="medium",
                title=f'Business flow "{name}" is undocumented',
                description=(
                    f'Feature "{name}" ({key}) exposes routes/endpoints but has no linked wiki '
                    f"article documenting its business flow: {surface}"
                ),
                evidence=f"routes={routes}; api_endpoints={endpoints}",
                subject_type="feature",
                subject_id=key,
            )
        )
    return findings


async def _load_business_logic_docs() -> list[dict[str, Any]]:
    try:
        docs = await query_items(QA_BUSINESS_LOGIC_APP, strict=True)
    except Exception as exc:  # noqa: BLE001 — sibling store may not exist yet
        logger.debug("qa business-logic store unavailable: %s", exc)
        return []
    return [doc for doc in docs or [] if isinstance(doc, dict)]


async def detect_business_logic_mismatches(
    catalog: Iterable[dict[str, Any]] | None = None,
    docs: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Compare documented business logic against implemented features/routes."""
    if catalog is None:
        import feature_catalog

        catalog = await feature_catalog.build_feature_catalog()
    entries = [entry for entry in catalog or [] if isinstance(entry, dict)]
    if docs is None:
        docs = await _load_business_logic_docs()

    lookup: dict[str, dict[str, Any]] = {}
    for entry in entries:
        for candidate in (
            entry.get("key"),
            entry.get("name"),
            entry.get("canonical_feature_key"),
            *(entry.get("aliases") or []),
        ):
            value = _strip(candidate).casefold()
            if value:
                lookup.setdefault(value, entry)

    findings: list[dict[str, Any]] = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        feature_name = _strip(
            doc.get("feature")
            or doc.get("feature_key")
            or doc.get("flow")
            or doc.get("subject")
        )
        if not feature_name:
            continue
        entry = lookup.get(feature_name.casefold())
        if entry is None:
            findings.append(
                _finding(
                    category="business_logic_mismatch",
                    severity="medium",
                    title=f'Business logic "{feature_name}" has no matching implementation',
                    description=(
                        f"QA business-logic documentation references {feature_name}, but no "
                        "matching feature exists in the feature catalog."
                    ),
                    evidence=f"documented feature/key: {feature_name}",
                    subject_type="business_flow",
                    subject_id=feature_name,
                )
            )
            continue
        documented = doc.get("api_endpoints") or doc.get("endpoints") or []
        if not isinstance(documented, (list, tuple)):
            documented = [documented]
        implemented = {
            _strip(value)
            for value in [
                *(entry.get("api_endpoints") or []),
                *(entry.get("routes") or []),
            ]
            if _strip(value)
        }
        missing = [
            str(endpoint)
            for endpoint in documented
            if str(endpoint).strip() and str(endpoint).strip() not in implemented
        ]
        if missing:
            findings.append(
                _finding(
                    category="business_logic_mismatch",
                    severity="high",
                    title=f'Business logic for "{feature_name}" disagrees with implementation',
                    description=(
                        f"Business-logic documentation for {feature_name} references endpoints "
                        f"not present in the feature catalog: {', '.join(missing)}"
                    ),
                    evidence=f"missing={missing}; implemented={sorted(implemented)}",
                    subject_type="feature",
                    subject_id=_strip(entry.get("key")) or feature_name,
                )
            )
    return findings


def _clean_item(raw: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in raw.items() if key != "app"}


async def _load_gaps() -> list[dict[str, Any]]:
    items = await query_items(GAP_REGISTER_APP, strict=True)
    gaps = []
    for raw in items or []:
        if isinstance(raw, dict) and raw.get("id"):
            gaps.append(_clean_item(raw))
    return gaps


def _merge_gap(
    existing: dict[str, Any] | None,
    finding: dict[str, Any],
    now: str,
) -> tuple[dict[str, Any], bool, bool]:
    """Return (merged gap, is_new, suppressed)."""
    fp = str(finding.get("fingerprint") or "")
    if existing is not None:
        if existing.get("status") == "dismissed":
            return _clean_item(existing), False, True
        merged = {
            **_clean_item(existing),
            "category": finding["category"],
            "severity": finding["severity"],
            "title": finding["title"],
            "description": finding["description"],
            "evidence": finding["evidence"],
            "subject_type": finding["subject_type"],
            "subject_id": finding["subject_id"],
            "fingerprint": fp,
            "last_seen_at": now,
            "seen_count": int(existing.get("seen_count") or 1) + 1,
            "updated_at": now,
        }
        return QaGap(**merged).model_dump(), False, False

    gap = QaGap(
        id=f"gap-{uuid.uuid4().hex[:12]}",
        fingerprint=fp,
        category=finding["category"],
        severity=finding["severity"],
        title=finding["title"],
        description=finding["description"],
        evidence=finding["evidence"],
        subject_type=finding["subject_type"],
        subject_id=finding["subject_id"],
        source="qa-scanner",
        status="open",
        first_seen_at=now,
        last_seen_at=now,
        seen_count=1,
        created_at=now,
        updated_at=now,
    ).model_dump()
    return gap, True, False


async def upsert_gap(
    finding: dict[str, Any], *, now: datetime | None = None
) -> dict[str, Any]:
    """Insert or update one gap finding by fingerprint."""
    current = _iso(now)
    gaps = await _load_gaps()
    existing = next(
        (gap for gap in gaps if gap.get("fingerprint") == finding.get("fingerprint")),
        None,
    )
    merged, is_new, suppressed = _merge_gap(existing, finding, current)
    if suppressed:
        return merged
    await put_item(
        GAP_REGISTER_APP, merged["id"], **{k: v for k, v in merged.items() if k != "id"}
    )
    return merged


async def run_gap_scan(*, now: datetime | None = None) -> dict[str, Any]:
    """Run every QA gap detector and log findings to the register only."""
    current = _iso(now)
    detections: list[dict[str, Any]] = []
    errors: list[str] = []
    detectors = (
        ("missing_acceptance_and_edge_cases", detect_missing_acceptance_and_edge_gaps),
        ("undocumented_business_flows", detect_undocumented_business_flows),
        ("business_logic_mismatches", detect_business_logic_mismatches),
    )
    for name, detector in detectors:
        try:
            detections.extend(await detector())
        except Exception as exc:  # noqa: BLE001 — one detector must not break the scan
            logger.warning("qa gap detector %s failed: %s", name, exc)
            errors.append(f"{name}: {str(exc) or type(exc).__name__}")

    existing = await _load_gaps()
    by_fp = {gap.get("fingerprint"): gap for gap in existing if gap.get("fingerprint")}
    created = updated = suppressed = 0
    touched: dict[str, dict[str, Any]] = {}

    for finding in detections:
        fp = str(finding.get("fingerprint") or "")
        merged, is_new, was_suppressed = _merge_gap(by_fp.get(fp), finding, current)
        if was_suppressed:
            suppressed += 1
            continue
        if is_new:
            created += 1
        else:
            updated += 1
        await put_item(
            GAP_REGISTER_APP,
            merged["id"],
            **{k: v for k, v in merged.items() if k != "id"},
        )
        by_fp[fp] = merged
        touched[merged["id"]] = merged

    by_category = dict(Counter(finding["category"] for finding in detections))
    items = sorted(
        touched.values(),
        key=lambda gap: (
            gap.get("severity") == "high",
            gap.get("severity") == "medium",
            gap.get("created_at") or "",
        ),
        reverse=True,
    )
    result = {
        "scanned_at": current,
        "created": created,
        "updated": updated,
        "suppressed": suppressed,
        "total": len(items),
        "by_category": by_category,
        "errors": errors,
        "items": items,
    }
    try:
        await put_item(
            GAP_SCAN_STATE_APP,
            GAP_SCAN_STATE_ID,
            last_scan_at=current,
            created=created,
            updated=updated,
            suppressed=suppressed,
            total=len(items),
            by_category=by_category,
            errors=errors,
        )
    except Exception as exc:  # noqa: BLE001 — scan state is best effort
        logger.warning("could not persist QA gap scan state: %s", exc)
    
    # Record outcome for QA agent (COM-27)
    try:
        from agent_outcomes import record_outcome
        await record_outcome(
            agent_id="qa",
            source="gap-scan",
            signal="scan-complete",
            timestamp=current,
            evidence=f"QA gap scan completed: {created} created, {updated} updated, {suppressed} suppressed, {len(items)} total",
            evidence_url=None,
            details={"created": created, "updated": updated, "suppressed": suppressed, "total": len(items), "by_category": by_category},
        )
    except Exception as exc:  # noqa: BLE001 — outcome recording fails soft
        logger.warning("Failed to record QA gap scan outcome: %s", exc)
    
    return result


async def list_gaps(
    *,
    category: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    subject_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    gaps = await _load_gaps()
    if category:
        gaps = [gap for gap in gaps if gap.get("category") == category]
    if status:
        gaps = [gap for gap in gaps if gap.get("status") == status]
    if severity:
        gaps = [gap for gap in gaps if gap.get("severity") == severity]
    if subject_type:
        gaps = [gap for gap in gaps if gap.get("subject_type") == subject_type]
    gaps.sort(
        key=lambda gap: str(gap.get("updated_at") or gap.get("created_at") or ""),
        reverse=True,
    )
    total = len(gaps)
    start = max(0, int(offset or 0))
    end = start + max(0, int(limit or 0))
    return {"items": gaps[start:end], "total": total}


async def get_gap(gap_id: str) -> dict[str, Any] | None:
    if not _strip(gap_id):
        return None
    for gap in await _load_gaps():
        if gap.get("id") == gap_id:
            return gap
    return None


async def triage_gap(
    gap_id: str,
    action: str,
    note: str = "",
    actor: str = "product-owner",
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record a human triage decision (accept, dismiss or reopen) on one gap."""
    if action not in VALID_TRIAGE_ACTIONS:
        raise QaGapValidationError(f"unknown triage action: {action}")
    note = _strip(note)
    if action == "dismiss" and not note:
        raise QaGapValidationError("dismissing a gap requires a note")
    gap = await get_gap(gap_id)
    if gap is None:
        raise QaGapNotFoundError(gap_id)
    current = _iso(now)
    status = VALID_TRIAGE_ACTIONS[action]
    updated = {
        **gap,
        "status": status,
        "triage_note": note,
        "triaged_by": _strip(actor) or "product-owner",
        "triaged_at": current,
        "updated_at": current,
        "history": [
            *(gap.get("history") or []),
            {
                "action": action,
                "status": status,
                "note": note,
                "actor": _strip(actor) or "product-owner",
                "at": current,
            },
        ],
    }
    await put_item(
        GAP_REGISTER_APP,
        updated["id"],
        **{k: v for k, v in updated.items() if k != "id"},
    )
    
    # Record outcome for QA agent (COM-27)
    try:
        from agent_outcomes import record_outcome
        await record_outcome(
            agent_id="qa",
            source=f"gap-triage-{gap_id}",
            signal=f"triage-{action}",
            timestamp=current,
            evidence=f"QA gap {gap_id} triaged with action: {action}. Note: {note or 'None'}",
            evidence_url=None,
            details={"gap_id": gap_id, "action": action, "status": status},
        )
    except Exception as exc:  # noqa: BLE001 — outcome recording fails soft
        logger.warning("Failed to record QA triage outcome for gap %s: %s", gap_id, exc)
    
    return updated
