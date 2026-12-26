"""Models for the QA gap register (COM-55).

Gaps are register-only findings: the scanner records them and a human
(product owner) triages them. Nothing here creates stories.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

GapCategory = Literal[
    "missing_acceptance_criteria",
    "undocumented_business_flow",
    "untested_edge_case",
    "business_logic_mismatch",
]
GapSeverity = Literal["low", "medium", "high"]
GapStatus = Literal["open", "accepted", "dismissed"]


class QaGap(BaseModel):
    id: str = Field(default_factory=lambda: f"gap-{uuid.uuid4().hex[:12]}")
    fingerprint: str = ""
    category: GapCategory
    severity: GapSeverity = "medium"
    title: str
    description: str = ""
    evidence: str = ""
    subject_type: str = ""
    subject_id: str = ""
    source: str = "qa-scanner"
    status: GapStatus = "open"
    triage_note: str = ""
    triaged_by: str = ""
    triaged_at: str | None = None
    first_seen_at: str = ""
    last_seen_at: str = ""
    seen_count: int = 1
    created_at: str = ""
    updated_at: str = ""
    history: list[dict[str, Any]] = Field(default_factory=list)


class QaGapListResponse(BaseModel):
    items: list[QaGap] = Field(default_factory=list)
    total: int = 0


class QaGapScanResponse(BaseModel):
    scanned_at: str = ""
    created: int = 0
    updated: int = 0
    suppressed: int = 0
    total: int = 0
    by_category: dict[str, int] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    items: list[QaGap] = Field(default_factory=list)


class QaGapTriageRequest(BaseModel):
    action: Literal["accept", "dismiss", "reopen"]
    note: str = ""
    actor: str = "product-owner"
