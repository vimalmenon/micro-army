"""Persisted code-analysis findings store (COM-11668).

Findings are stored in their own Clio KV app, ``code-findings`` (separate from
per-story ``code-analysis`` rows and ``code-suggestions``).  Nothing here
auto-creates tickets: approval/dismissal and the sweep are sibling stories.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from athena_client import UpstreamError
from clio_client import get_item, put_item, query_items
from code_findings_models import CodeFinding, CodeFindingListResponse

logger = logging.getLogger(__name__)

CODE_FINDINGS_APP = "code-findings"

RULE_CATALOG_SOURCE = "wiki:coding-standards + repo gates (pytest, admin tsc/oxlint/vitest/responsive/accessibility)"

RULE_CATALOG: list[dict[str, str]] = [
    {
        "rule_id": "missing-pytest-gate",
        "category": "missing-test",
        "severity": "high",
        "description": "New or changed backend behaviour lacks a targeted pytest test gate.",
    },
    {
        "rule_id": "hand-rolled-ui-component",
        "category": "standardisation",
        "severity": "medium",
        "description": "Admin UI hand-rolls a component instead of reusing the shared ui/* primitives.",
    },
    {
        "rule_id": "unbounded-list-query",
        "category": "bug-risk",
        "severity": "high",
        "description": "Unbounded list query: list endpoint or store query reads without a bounded limit/offset.",
    },
    {
        "rule_id": "todo-fixme-marker",
        "category": "gap",
        "severity": "low",
        "description": "TODO/FIXME/XXX marker left in code needs to be resolved or tracked.",
    },
    {
        "rule_id": "duplicated-helper",
        "category": "duplication",
        "severity": "medium",
        "description": "Duplicated helper logic should be extracted into one shared implementation.",
    },
    {
        "rule_id": "dead-export",
        "category": "dead-code",
        "severity": "low",
        "description": "Unused export or dead code path should be removed or wired up.",
    },
    {
        "rule_id": "admin-ui-accessibility-gate",
        "category": "standardisation",
        "severity": "medium",
        "description": "Admin UI misses a repo gate: 375px-safe layout, 44px touch targets, semantic keyboard/ARIA and AA contrast.",
    },
]

VALID_CATEGORIES = {
    "gap",
    "bug-risk",
    "standardisation",
    "missing-test",
    "duplication",
    "dead-code",
}
VALID_SEVERITIES = {"low", "medium", "high"}
VALID_STATUSES = {"pending", "approved", "dismissed"}

RULE_BY_ID: dict[str, dict[str, str]] = {
    rule["rule_id"]: rule for rule in RULE_CATALOG
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def fingerprint(rule_id: str, unit_id: str, symbol_or_line_anchor: str) -> str:
    """Stable sha1 fingerprint for deduplicating a finding across sweeps."""
    raw = f"{rule_id}:{unit_id}:{symbol_or_line_anchor}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _version_fields() -> tuple[float, str]:
    return (0.0, "")


def _as_dict(finding: dict | CodeFinding) -> dict:
    if isinstance(finding, CodeFinding):
        return finding.model_dump()
    if isinstance(finding, dict):
        return dict(finding)
    raise TypeError("finding must be a dict or CodeFinding")


def _normalize_record(data: dict) -> dict:
    """Fill defaults and validate via CodeFinding without requiring app/id noise."""
    data = dict(data)
    data.pop("app", None)
    rule = RULE_BY_ID.get(str(data.get("rule_id") or ""))
    if rule:
        data.setdefault("category", rule["category"])
        data.setdefault("severity", rule["severity"])
        if not data.get("title"):
            data["title"] = rule["description"]
    if not data.get("id"):
        data["id"] = f"cf-{uuid.uuid4().hex[:12]}"
    if not data.get("status"):
        data["status"] = "pending"
    if data.get("created_identifier") is None and "created_identifier" not in data:
        data["created_identifier"] = None
    # Remove helper-only anchor input before model validation.
    data.pop("symbol_or_line_anchor", None)
    data.pop("anchor", None)
    model = CodeFinding(**data)
    return model.model_dump()


async def upsert_finding(
    finding: dict | CodeFinding | None = None, **fields: Any
) -> dict:
    """Insert a finding or update the existing row with the same fingerprint.

    - Existing pending/approved fingerprint: update ``last_seen_at``, increment
      ``seen_count`` and refresh descriptive fields; keep id, status,
      first_seen_at, created_identifier and dismiss_reason.
    - Existing dismissed fingerprint: suppress entirely (no write) and return
      the dismissed row unchanged.
    - New fingerprint: create ``cf-<12hex>`` with seen_count=1 and status
      pending.
    """
    data = _as_dict(finding) if finding is not None else {}
    data.update(fields)

    anchor = (
        data.get("symbol_or_line_anchor")
        or data.get("anchor")
        or f"{data.get('file', '')}:{data.get('line', '')}"
    )
    data.pop("symbol_or_line_anchor", None)
    data.pop("anchor", None)
    if not data.get("fingerprint"):
        data["fingerprint"] = fingerprint(
            str(data.get("rule_id") or ""),
            str(data.get("unit_id") or ""),
            str(anchor),
        )
    data = {"id": data.get("id") or f"cf-{uuid.uuid4().hex[:12]}", **{k: v for k, v in data.items() if k != "id"}}
    data = _normalize_record(data)
    fp = data["fingerprint"]

    existing_items = await query_items(CODE_FINDINGS_APP)
    existing = next(
        (
            item
            for item in existing_items or []
            if isinstance(item, dict) and item.get("fingerprint") == fp
        ),
        None,
    )
    now = _now()

    if existing is not None:
        if existing.get("status") == "dismissed":
            # Suppression: dismissed findings are never re-created or touched.
            return {k: v for k, v in existing.items() if k != "app"}

        merged = {
            k: v
            for k, v in existing.items()
            if k not in {"app", "id"}
        }
        # Refresh descriptive fields from the latest observation, but preserve
        # review state, identity and first-seen history.
        for key in (
            "rule_id",
            "category",
            "severity",
            "repo",
            "unit_id",
            "file",
            "line",
            "title",
            "evidence",
            "what_to_fix",
            "suggested_ticket_title",
            "suggested_ticket_description",
            "sweep_run_id",
        ):
            if key in data and data[key] not in (None, ""):
                merged[key] = data[key]
        merged["id"] = existing.get("id") or data["id"]
        merged["fingerprint"] = fp
        merged["first_seen_at"] = existing.get("first_seen_at") or data.get("first_seen_at") or now
        merged["last_seen_at"] = now
        merged["seen_count"] = int(existing.get("seen_count") or 1) + 1
        merged["status"] = existing.get("status") or "pending"
        merged["created_identifier"] = existing.get("created_identifier")
        merged["dismiss_reason"] = existing.get("dismiss_reason") or ""
        merged["created_at"] = existing.get("created_at") or data.get("created_at") or now
        merged["updated_at"] = now
        normalized = _normalize_record(merged)
        await put_item(CODE_FINDINGS_APP, normalized["id"], **normalized)
        return normalized

    # New finding.
    data["first_seen_at"] = now
    data["last_seen_at"] = now
    data["created_at"] = now
    data["updated_at"] = now
    data["seen_count"] = 1
    data["status"] = "pending"
    data["created_identifier"] = None
    data["dismiss_reason"] = ""
    normalized = _normalize_record(data)
    await put_item(CODE_FINDINGS_APP, normalized["id"], **normalized)
    return normalized


async def list_findings(
    status: str | None = None,
    repo: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> dict:
    """List stored findings with exact-match filters and pagination."""
    items = await query_items(CODE_FINDINGS_APP)
    findings: list[dict] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        item = {k: v for k, v in raw.items() if k != "app"}
        if not item.get("id"):
            item["id"] = raw.get("id", "")
        findings.append(item)

    if status is not None:
        findings = [item for item in findings if item.get("status") == status]
    if repo is not None:
        findings = [item for item in findings if item.get("repo") == repo]
    if severity is not None:
        findings = [item for item in findings if item.get("severity") == severity]
    if category is not None:
        findings = [item for item in findings if item.get("category") == category]

    findings.sort(
        key=lambda item: str(
            item.get("last_seen_at") or item.get("updated_at") or item.get("created_at") or ""
        ),
        reverse=True,
    )
    total = len(findings)
    start = max(0, int(offset or 0))
    if limit is not None:
        end = start + max(0, int(limit))
        findings = findings[start:end]
    elif start:
        findings = findings[start:]
    return {"items": findings, "total": total}


class FindingNotFoundError(Exception):
    """Raised when a finding id does not exist in the code-findings store."""


async def get_finding(finding_id: str) -> dict | None:
    """Read one finding by id (query the app, with direct item lookup fallback)."""
    if not isinstance(finding_id, str) or not finding_id.strip():
        return None
    items = await query_items(CODE_FINDINGS_APP)
    for raw in items or []:
        if isinstance(raw, dict) and raw.get("id") == finding_id:
            return {k: v for k, v in raw.items() if k != "app"}
    try:
        item = await get_item(CODE_FINDINGS_APP, finding_id)
    except Exception:  # noqa: BLE001 - item lookup is best-effort
        item = None
    if isinstance(item, dict) and item.get("id", finding_id) == finding_id:
        return {k: v for k, v in item.items() if k != "app"}
    return None


async def approve_finding(finding_id: str) -> dict:
    """Approve a finding: create exactly one story and persist its identifier.

    Idempotent: an already-approved finding with a created_identifier returns
    immediately without creating another story.  On story-creation failure the
    finding is left pending (nothing is written) and UpstreamError is raised.
    """
    finding = await get_finding(finding_id)
    if finding is None:
        raise FindingNotFoundError(finding_id)
    if finding.get("status") == "approved" and finding.get("created_identifier"):
        return finding

    title = (
        str(finding.get("suggested_ticket_title") or "").strip()
        or str(finding.get("title") or "").strip()
        or f"Fix {finding.get('rule_id') or 'code finding'} in {finding.get('file') or finding.get('unit_id') or 'repo'}"
    )
    description = (
        str(finding.get("suggested_ticket_description") or "").strip()
        or str(finding.get("what_to_fix") or "").strip()
        or str(finding.get("evidence") or "").strip()
        or title
    )
    try:
        from po import create_story

        created = await create_story(title, description, profile="admin")
    except Exception as exc:  # noqa: BLE001 - fail-soft, UI can retry
        logger.error("code finding approve failed for %s: %s", finding_id, exc)
        raise UpstreamError(f"could not create story for finding {finding_id}: {exc}") from exc

    identifier = str((created or {}).get("identifier") or "").strip() if isinstance(created, dict) else ""
    if not identifier:
        logger.error("code finding approve failed for %s: create_story returned no identifier", finding_id)
        raise UpstreamError(f"could not create story for finding {finding_id}: missing identifier")

    now = _now()
    updated = {
        **finding,
        "id": finding.get("id") or finding_id,
        "status": "approved",
        "created_identifier": identifier,
        "updated_at": now,
        "dismiss_reason": "",
    }
    fields = {k: v for k, v in updated.items() if k not in {"app"}}
    await put_item(CODE_FINDINGS_APP, updated["id"], **fields)
    return updated


async def dismiss_finding(finding_id: str, reason: str = "") -> dict:
    """Dismiss a finding with a reason; its fingerprint is suppressed by upsert."""
    finding = await get_finding(finding_id)
    if finding is None:
        raise FindingNotFoundError(finding_id)
    now = _now()
    updated = {
        **finding,
        "id": finding.get("id") or finding_id,
        "status": "dismissed",
        "dismiss_reason": str(reason or ""),
        "updated_at": now,
    }
    fields = {k: v for k, v in updated.items() if k not in {"app"}}
    await put_item(CODE_FINDINGS_APP, updated["id"], **fields)
    return updated
