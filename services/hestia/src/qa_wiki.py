"""QA wiki namespace and business-logic store (COM-54).

QA (``quality-analyst``) owns three wiki articles stored in the shared wiki
partition (``app="wiki"`` via Clio):

- ``qa-standards`` — QA standards and epic-level validation process
- ``qa-business-logic`` — living per-feature business-logic documentation index
- ``qa-gap-register`` — gap register with human triage (register-only)

Structured records live in their own Clio KV partitions:

- ``qa-business-logic`` — one document per feature/profile from the QA scanner
- ``qa-gap-register`` — deduplicated gaps (no automatic story filing)

This module is the documentation and persistence foundation for the QA scanner
(COM-53) and gap reporting (COM-55); it mirrors the documentation scope owned
by coding-standards (code-analyst) and design-standards (ux-designer).
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from athena_client import UpstreamError
from clio_client import get_item, get_item_strict, put_item, put_wiki_article, query_items
from shared.profiles import STORY_PROFILES

logger = logging.getLogger(__name__)

QA_OWNER = "quality-analyst"
QA_NAMESPACE = "qa"
QA_WIKI_TAG = "qa"
WIKI_APP = "wiki"

QA_STANDARDS_ARTICLE_ID = "qa-standards"
QA_BUSINESS_LOGIC_ARTICLE_ID = "qa-business-logic"
QA_GAP_REGISTER_ARTICLE_ID = "qa-gap-register"
QA_WIKI_ARTICLE_IDS = (
    QA_STANDARDS_ARTICLE_ID,
    QA_BUSINESS_LOGIC_ARTICLE_ID,
    QA_GAP_REGISTER_ARTICLE_ID,
)

QA_BUSINESS_LOGIC_APP = "qa-business-logic"
QA_GAP_REGISTER_APP = "qa-gap-register"

GAP_CATEGORIES = (
    "missing-acceptance-criteria",
    "undocumented-business-flow",
    "untested-edge-case",
    "logic-mismatch",
)
GAP_SEVERITIES = ("low", "medium", "high", "critical")
GAP_STATUSES = ("open", "triaged", "accepted", "resolved", "dismissed")
CLOSED_GAP_STATUSES = ("resolved", "dismissed")

QA_STANDARDS_CONTENT = """# QA standards — epic-level validation

QA-owned standards used by the quality-analyst when validating stories, epics and
business logic. These are living standards: gaps found during validation feed the
gap register and, once triaged, update these rules.

## 1. Mandate and independence

- QA performs independent verification of delivered work; implementers never
  self-certify their own stories.
- Story-level sign-off verifies every acceptance criterion with evidence.
- Epic-level validation verifies: all child stories are Done with individually
  verified acceptance criteria, the epic's own acceptance criteria are
  collectively satisfied, no cross-story regressions or gaps remain, and the epic
  can roll up to Done.
- QA findings never auto-file stories. Gaps are recorded in the gap register for
  product-owner triage.

## 2. Evidence required for sign-off

Every verdict must cite concrete evidence:

1. Targeted tests and coverage results for changed/new code.
2. CI checks green on the merged PR (list check names) plus merge SHA.
3. Live verification or read-back where applicable (deployed route, image tag,
   wiki article contents, UI flow).
4. An acceptance-criteria mapping: each criterion → evidence → pass/fail.
5. Any limitations or environment constraints stated plainly.

A failed review returns the story to In Progress with actionable findings; a pass
records the verdict and moves the story to Done through the QA gate.

## 3. Profile-adaptive scope

Validation scope follows the story's profile: `admin`, `completeautomate`, or
`vimalmenon`. The QA scanner reads the profile scope definition and only scans
features, routes and endpoints inside that profile's scope. Shared platform
behaviour is validated once and linked from affected profiles.

## 4. Business-logic documentation

Each feature's business logic is documented exhaustively in the
`qa-business-logic` wiki article and in the structured Clio store
`app="qa-business-logic"` (one document per feature/profile, updated by the QA
scanner). Documentation covers: purpose and actors, user/business flows, decision
rules and invariants, API endpoints and UI routes, data side effects, edge cases
and acceptance criteria.

## 5. Gap register

Gaps are logged to the `qa-gap-register` wiki article and the structured Clio
store `app="qa-gap-register"`. Gap categories: missing acceptance criteria,
undocumented business flow, untested edge case, business-logic vs implementation
mismatch. Severity is low/medium/high/critical; status flows
open → triaged → accepted → resolved/dismissed. Only a human (product owner)
triages the register.

## 6. Related standards

- `coding-standards` — code-analyst engineering and gate rules.
- `design-standards` — ux-designer UI/UX and component-library rules.
- `story-structure` — story grouping, acceptance criteria and In Review lifecycle.
"""

QA_BUSINESS_LOGIC_CONTENT = """# QA business logic register

Living documentation of the platform's business logic, owned by the
quality-analyst and produced by the QA feature scanner.

## What this article tracks

For every feature in the active profile scope the scanner records:

- **Purpose and actors** — what the feature does and who uses it.
- **Business flows** — the end-to-end paths users and services take.
- **Decision rules and invariants** — conditions, thresholds, validations and
  rules that must hold; including owner decisions and guideline precedence.
- **API endpoints and UI routes** — the concrete surface implementing the flow.
- **Data effects** — records written/read, partitions and lifecycle state.
- **Edge cases** — boundary conditions, failure modes and recovery behaviour.
- **Acceptance criteria** — the verifiable criteria that prove the flow works.

## Backing store

Structured documents are persisted in the Clio KV partition
`app="qa-business-logic"`, keyed by `<profile>:<feature-slug>` (use `all` for
shared logic). Each record has `feature`, `feature_slug`, `profile`, `source`,
`documentation`, `created_at` and `updated_at`.

- `qa_wiki.save_business_logic_doc(...)` upserts a feature document.
- `qa_wiki.list_business_logic_docs(...)` lists and filters by profile/feature.
- `qa_wiki.sync_qa_business_logic_article()` renders the stored documents into
  this wiki article.

## Profiles

Documentation is profile-aware: `admin`, `completeautomate`, and `vimalmenon`
scopes are documented separately (with `all` for shared platform logic) so QA
validation stays aligned with each product surface.

This article is intentionally a living register: the scanner updates it as the
implementation evolves, and QA compares implementation against the documented
flows when validating epics.
"""

QA_GAP_REGISTER_CONTENT = """# QA gap register

Register-only record of gaps identified by quality-analyst validation and the QA
feature scanner. Findings are logged here for human triage — they never
auto-create stories, tickets or backlog items.

## Gap categories

- `missing-acceptance-criteria` — story or epic lacks verifiable criteria.
- `undocumented-business-flow` — an implemented flow has no business-logic doc.
- `untested-edge-case` — a boundary/failure path has no test coverage.
- `logic-mismatch` — implemented behaviour contradicts documented business logic
  or an owner decision.

## Severity and status

- Severity: `low`, `medium`, `high`, `critical`.
- Status lifecycle: `open` → `triaged` → `accepted` → `resolved` or `dismissed`.
- Only humans (product owner) triage the register. Triaging records the status,
  triage note, reviewer and timestamp.

## Backing store

Gaps are persisted in the Clio KV partition `app="qa-gap-register"`. Rows are
deduplicated by a stable fingerprint of
`profile + feature + category + title + location`; repeats increment
`seen_count` and refresh `last_seen_at` instead of duplicating rows. Resolved and
dismissed gaps suppress re-creation of the same fingerprint.

- `qa_wiki.upsert_gap(...)` records or refreshes a gap.
- `qa_wiki.list_gaps(...)` lists gaps with status/profile/category/feature filters.
- `qa_wiki.update_gap_status(...)` records human triage decisions.
- `qa_wiki.sync_qa_gap_register_article()` renders the stored gaps into this
  wiki article.

## Current register

No gaps recorded yet. New gaps are appended by QA validation and the QA scanner;
the product owner triages them from the structured store.
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if not slug:
        raise ValueError("feature must contain alphanumeric characters")
    return slug


def _normalize_profile(profile: str | None) -> str:
    wanted = (profile or "all").strip().lower()
    if wanted in ("", "all", "*"):
        return "all"
    if wanted not in STORY_PROFILES:
        allowed = ", ".join(("all", *STORY_PROFILES))
        raise ValueError(f"unknown profile '{wanted}' (allowed: {allowed})")
    return wanted


def _normalize_gap_category(category: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", str(category or "").strip().lower()).strip("-")
    if normalized not in GAP_CATEGORIES:
        allowed = ", ".join(GAP_CATEGORIES)
        raise ValueError(f"unknown gap category '{category}' (allowed: {allowed})")
    return normalized


def _normalize_gap_severity(severity: str | None) -> str:
    value = (severity or "medium").strip().lower()
    if value not in GAP_SEVERITIES:
        allowed = ", ".join(GAP_SEVERITIES)
        raise ValueError(f"unknown gap severity '{severity}' (allowed: {allowed})")
    return value


def _normalize_gap_status(status: str) -> str:
    value = str(status or "").strip().lower()
    if value not in GAP_STATUSES:
        allowed = ", ".join(GAP_STATUSES)
        raise ValueError(f"unknown gap status '{status}' (allowed: {allowed})")
    return value


def qa_wiki_article_specs() -> list[dict[str, Any]]:
    """Return the canonical QA wiki article definitions."""
    return [
        {
            "id": QA_STANDARDS_ARTICLE_ID,
            "title": "QA Standards — Epic-Level Validation",
            "content": QA_STANDARDS_CONTENT.strip(),
            "tags": [QA_WIKI_TAG, "standards", "validation", "quality-analyst"],
            "owner": QA_OWNER,
        },
        {
            "id": QA_BUSINESS_LOGIC_ARTICLE_ID,
            "title": "QA Business Logic Register",
            "content": QA_BUSINESS_LOGIC_CONTENT.strip(),
            "tags": [QA_WIKI_TAG, "business-logic", "documentation", "quality-analyst"],
            "owner": QA_OWNER,
        },
        {
            "id": QA_GAP_REGISTER_ARTICLE_ID,
            "title": "QA Gap Register",
            "content": QA_GAP_REGISTER_CONTENT.strip(),
            "tags": [QA_WIKI_TAG, "gap-register", "triage", "quality-analyst"],
            "owner": QA_OWNER,
        },
    ]


def qa_namespace_summary() -> dict[str, Any]:
    """Return a machine-readable summary of the QA wiki namespace."""
    return {
        "namespace": QA_NAMESPACE,
        "owner": QA_OWNER,
        "articles": [spec["id"] for spec in qa_wiki_article_specs()],
        "stores": [QA_BUSINESS_LOGIC_APP, QA_GAP_REGISTER_APP],
    }


async def seed_qa_wiki_articles(*, overwrite: bool = False) -> dict[str, Any]:
    """Create missing QA wiki articles in the shared wiki partition.

    Existing articles are preserved by default so scanner/triage updates are not
    overwritten on restart. Fail-soft per article: Clio errors are collected in
    ``errors`` and never stop the other articles or service startup.
    """
    created: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []
    errors: list[dict[str, str]] = []

    for spec in qa_wiki_article_specs():
        article_id = spec["id"]
        try:
            existing = await get_item_strict(WIKI_APP, article_id)
        except Exception as exc:  # noqa: BLE001 — fail-soft seed
            logger.warning("qa wiki seed read failed for %s: %s", article_id, exc)
            errors.append({"id": article_id, "error": str(exc)})
            continue

        if existing is not None and not overwrite:
            skipped.append(article_id)
            continue

        try:
            await put_wiki_article(
                article_id,
                spec["title"],
                spec["content"],
                spec["tags"],
                author=QA_OWNER,
            )
        except Exception as exc:  # noqa: BLE001 — fail-soft seed
            logger.warning("qa wiki seed write failed for %s: %s", article_id, exc)
            errors.append({"id": article_id, "error": str(exc)})
            continue

        if existing is None:
            created.append(article_id)
        else:
            updated.append(article_id)

    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "total": len(QA_WIKI_ARTICLE_IDS),
    }


def business_logic_doc_id(feature: str, profile: str | None = "all") -> str:
    """Build the canonical Clio record id for a business-logic document."""
    return f"{_normalize_profile(profile)}:{_slugify(feature)}"


async def save_business_logic_doc(
    feature: str,
    documentation: dict[str, Any],
    *,
    profile: str = "all",
    source: str = "qa_scanner",
    feature_id: str | None = None,
) -> dict[str, Any]:
    """Upsert structured business-logic documentation for one feature/profile."""
    feature_name = str(feature or "").strip()
    if not feature_name:
        raise ValueError("feature is required")
    if not isinstance(documentation, dict):
        raise ValueError("documentation must be an object")
    profile_key = _normalize_profile(profile)
    doc_id = f"{profile_key}:{_slugify(feature_name)}"
    now = _now()
    existing = await get_item(QA_BUSINESS_LOGIC_APP, doc_id)
    item: dict[str, Any] = {
        "app": QA_BUSINESS_LOGIC_APP,
        "id": doc_id,
        "feature": feature_name,
        "feature_slug": _slugify(feature_name),
        "feature_id": feature_id or _slugify(feature_name),
        "profile": profile_key,
        "source": source,
        "documentation": documentation,
        "created_at": (existing or {}).get("created_at") or now,
        "updated_at": now,
    }
    await put_item(
        QA_BUSINESS_LOGIC_APP,
        doc_id,
        **{key: value for key, value in item.items() if key not in ("app", "id")},
    )
    return item


async def get_business_logic_doc(
    feature: str, *, profile: str = "all"
) -> dict[str, Any] | None:
    """Fetch one business-logic document by feature/profile (None if missing)."""
    return await get_item(QA_BUSINESS_LOGIC_APP, business_logic_doc_id(feature, profile))


async def list_business_logic_docs(
    *, profile: str | None = None, feature: str | None = None
) -> list[dict[str, Any]]:
    """List business-logic documents, optionally filtered by profile/feature."""
    items = await query_items(QA_BUSINESS_LOGIC_APP)
    records = [item for item in items or [] if isinstance(item, dict)]
    if profile is not None:
        wanted = _normalize_profile(profile)
        records = [
            item
            for item in records
            if str(item.get("profile") or "all") in (wanted, "all")
        ]
    if feature is not None:
        slug = _slugify(feature)
        records = [
            item
            for item in records
            if item.get("feature_slug") == slug
            or str(item.get("feature") or "").strip().lower() == feature.strip().lower()
        ]
    records.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    return records


def gap_fingerprint(
    feature: str,
    category: str,
    title: str,
    *,
    profile: str = "all",
    location: str = "",
) -> str:
    """Stable fingerprint for gap deduplication across scans."""
    raw = ":".join(
        (
            _normalize_profile(profile),
            _slugify(feature),
            _normalize_gap_category(category),
            " ".join(title.strip().lower().split()),
            " ".join(location.strip().lower().split()),
        )
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


async def upsert_gap(gap: dict[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    """Record or refresh a gap in the QA gap register.

    Repeats of the same fingerprint increment ``seen_count`` and refresh
    ``last_seen_at``. Closed (resolved/dismissed) fingerprints are suppressed
    unless ``reopen=True`` is explicitly supplied; human triage fields are
    preserved.
    """
    data: dict[str, Any] = {}
    if isinstance(gap, dict):
        data.update(gap)
    data.update(fields)

    feature = str(data.get("feature") or "").strip()
    if not feature:
        raise ValueError("feature is required")
    title = str(data.get("title") or data.get("description") or "").strip()
    if not title:
        raise ValueError("title is required")
    category = _normalize_gap_category(str(data.get("category") or ""))
    severity = _normalize_gap_severity(data.get("severity"))
    profile = _normalize_profile(data.get("profile"))
    location = str(data.get("location") or "").strip()
    fingerprint = str(data.get("fingerprint") or "") or gap_fingerprint(
        feature,
        category,
        title,
        profile=profile,
        location=location,
    )

    existing_items = await query_items(QA_GAP_REGISTER_APP)
    existing = next(
        (
            item
            for item in existing_items or []
            if isinstance(item, dict) and item.get("fingerprint") == fingerprint
        ),
        None,
    )
    now = _now()

    if existing is not None:
        if (
            str(existing.get("status") or "open") in CLOSED_GAP_STATUSES
            and not data.get("reopen")
        ):
            return existing
        updated: dict[str, Any] = {
            **existing,
            "title": title,
            "severity": severity,
            "description": str(data.get("description") or existing.get("description") or ""),
            "location": location or str(existing.get("location") or ""),
            "evidence": data.get("evidence") if data.get("evidence") is not None else existing.get("evidence", []),
            "details": data.get("details") if data.get("details") is not None else existing.get("details", {}),
            "last_seen_at": now,
            "updated_at": now,
            "seen_count": int(existing.get("seen_count") or 1) + 1,
        }
        if data.get("reopen") and str(existing.get("status") or "open") in CLOSED_GAP_STATUSES:
            updated["status"] = "open"
            updated["reopened_at"] = now
        await put_item(
            QA_GAP_REGISTER_APP,
            str(existing.get("id") or f"gap-{fingerprint[:12]}"),
            **{
                key: value
                for key, value in updated.items()
                if key not in ("app", "id")
            },
        )
        return updated

    gap_id = str(data.get("id") or f"gap-{fingerprint[:12]}")
    record: dict[str, Any] = {
        "app": QA_GAP_REGISTER_APP,
        "id": gap_id,
        "fingerprint": fingerprint,
        "feature": feature,
        "feature_slug": _slugify(feature),
        "profile": profile,
        "category": category,
        "severity": severity,
        "title": title,
        "description": str(data.get("description") or ""),
        "location": location,
        "evidence": data.get("evidence") if data.get("evidence") is not None else [],
        "details": data.get("details") if data.get("details") is not None else {},
        "source": str(data.get("source") or "qa_scanner"),
        "status": "open",
        "seen_count": 1,
        "triage_note": "",
        "triaged_by": "",
        "triaged_at": None,
        "first_seen_at": now,
        "last_seen_at": now,
        "created_at": now,
        "updated_at": now,
    }
    await put_item(
        QA_GAP_REGISTER_APP,
        gap_id,
        **{key: value for key, value in record.items() if key not in ("app", "id")},
    )
    return record


async def get_gap(gap_id: str) -> dict[str, Any] | None:
    """Fetch a gap by id (None if missing)."""
    return await get_item(QA_GAP_REGISTER_APP, gap_id)


async def list_gaps(
    *,
    status: str | None = None,
    profile: str | None = None,
    category: str | None = None,
    feature: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    """List gaps from the register with optional filters."""
    items = await query_items(QA_GAP_REGISTER_APP)
    records = [item for item in items or [] if isinstance(item, dict)]
    if status is not None:
        wanted_status = _normalize_gap_status(status)
        records = [item for item in records if item.get("status") == wanted_status]
    if profile is not None:
        wanted_profile = _normalize_profile(profile)
        records = [
            item
            for item in records
            if str(item.get("profile") or "all") in (wanted_profile, "all")
        ]
    if category is not None:
        wanted_category = _normalize_gap_category(category)
        records = [item for item in records if item.get("category") == wanted_category]
    if severity is not None:
        wanted_severity = _normalize_gap_severity(severity)
        records = [item for item in records if item.get("severity") == wanted_severity]
    if feature is not None:
        slug = _slugify(feature)
        records = [
            item
            for item in records
            if item.get("feature_slug") == slug
            or str(item.get("feature") or "").strip().lower() == feature.strip().lower()
        ]
    records.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    return records


async def update_gap_status(
    gap_id: str,
    status: str,
    *,
    triage_note: str | None = None,
    triaged_by: str | None = None,
) -> dict[str, Any]:
    """Record a human triage status transition for a gap."""
    new_status = _normalize_gap_status(status)
    item = await get_item(QA_GAP_REGISTER_APP, gap_id)
    if item is None:
        raise UpstreamError(f"gap {gap_id} not found")
    now = _now()
    item["status"] = new_status
    if triage_note is not None:
        item["triage_note"] = triage_note.strip()
    if triaged_by is not None:
        item["triaged_by"] = triaged_by.strip()
    if new_status != "open":
        item["triaged_at"] = item.get("triaged_at") or now
    item["updated_at"] = now
    await put_item(
        QA_GAP_REGISTER_APP,
        gap_id,
        **{key: value for key, value in item.items() if key not in ("app", "id")},
    )
    return item


def render_business_logic_markdown(docs: list[dict[str, Any]]) -> str:
    """Render stored business-logic documents into the wiki article body."""
    lines = [
        "# QA business logic register",
        "",
        "Living documentation of platform business logic, owned by the "
        f"{QA_OWNER} and backed by the Clio KV store `app=\"{QA_BUSINESS_LOGIC_APP}\"`.",
        "",
        "## Documented features",
        "",
    ]
    if not docs:
        lines.append("No business-logic documentation recorded yet.")
        return "\n".join(lines) + "\n"

    for item in docs:
        feature = item.get("feature") or item.get("feature_slug") or "Feature"
        profile = item.get("profile") or "all"
        lines.extend(
            [
                f"### {feature} ({profile})",
                "",
                f"- Record: `{item.get('id') or ''}`",
                f"- Source: {item.get('source') or 'unknown'}",
                f"- Updated: {item.get('updated_at') or ''}",
                "",
            ]
        )
        documentation = item.get("documentation")
        if isinstance(documentation, dict):
            summary = documentation.get("summary") or documentation.get("description")
            if summary:
                lines.extend([f"**Summary:** {summary}", ""])
            for key in (
                "flows",
                "rules",
                "endpoints",
                "routes",
                "edge_cases",
                "acceptance_criteria",
            ):
                value = documentation.get(key)
                if isinstance(value, list) and value:
                    lines.append(f"**{key.replace('_', ' ').title()}:**")
                    for entry in value:
                        lines.append(f"- {entry}")
                    lines.append("")
        else:
            lines.extend([str(documentation or ""), ""])
    return "\n".join(lines).rstrip() + "\n"


async def sync_qa_business_logic_article(
    docs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Publish the current business-logic store index to the QA wiki article."""
    records = docs if docs is not None else await list_business_logic_docs()
    markdown = render_business_logic_markdown(records)
    return await put_wiki_article(
        QA_BUSINESS_LOGIC_ARTICLE_ID,
        "QA Business Logic Register",
        markdown,
        [QA_WIKI_TAG, "business-logic", "documentation", "quality-analyst"],
        author=QA_OWNER,
    )


def render_gap_register_markdown(gaps: list[dict[str, Any]]) -> str:
    """Render stored gaps into the gap register wiki article body."""
    lines = [
        "# QA gap register",
        "",
        "Register-only gaps identified by QA validation and the QA scanner for "
        "human product-owner triage. Findings are never auto-filed as stories.",
        "",
        f"Backing store: Clio KV `app=\"{QA_GAP_REGISTER_APP}\"`.",
        "",
    ]
    counts = {status: 0 for status in GAP_STATUSES}
    for gap in gaps:
        status = str(gap.get("status") or "open")
        counts[status] = counts.get(status, 0) + 1
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Total gaps: {len(gaps)}")
    for status in GAP_STATUSES:
        lines.append(f"- {status}: {counts.get(status, 0)}")
    lines.extend(["", "## Register", ""])
    if not gaps:
        lines.append("No gaps recorded yet.")
        return "\n".join(lines) + "\n"

    for gap in gaps:
        lines.extend(
            [
                f"### [{gap.get('severity', 'medium')}] {gap.get('title') or 'Untitled gap'}",
                "",
                f"- ID: `{gap.get('id') or ''}`",
                f"- Feature: {gap.get('feature') or 'unknown'} ({gap.get('profile') or 'all'})",
                f"- Category: {gap.get('category') or 'unknown'}",
                f"- Status: {gap.get('status') or 'open'}",
                f"- Seen: {gap.get('seen_count') or 1} (last {gap.get('last_seen_at') or ''})",
            ]
        )
        if gap.get("description"):
            lines.append(f"- Description: {gap.get('description')}")
        if gap.get("location"):
            lines.append(f"- Location: {gap.get('location')}")
        if gap.get("triage_note"):
            lines.append(
                f"- Triage: {gap.get('status')} by {gap.get('triaged_by') or 'unknown'}"
                f" — {gap.get('triage_note')}"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


async def sync_qa_gap_register_article(
    gaps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Publish the current gap register store to the QA gap-register article."""
    records = gaps if gaps is not None else await list_gaps()
    markdown = render_gap_register_markdown(records)
    return await put_wiki_article(
        QA_GAP_REGISTER_ARTICLE_ID,
        "QA Gap Register",
        markdown,
        [QA_WIKI_TAG, "gap-register", "triage", "quality-analyst"],
        author=QA_OWNER,
    )


def new_gap_id() -> str:
    """Generate a random gap id (useful when a caller wants a non-hash id)."""
    return f"gap-{uuid.uuid4().hex[:12]}"
