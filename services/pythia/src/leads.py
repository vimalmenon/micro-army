"""Lead stage aggregation over the Clio LEAD_PARTITION store."""

from __future__ import annotations

import logging

from models import StageCount, StageCountsResponse
from store import list_leads

logger = logging.getLogger(__name__)


async def build_stage_counts(limit: int = 1000) -> StageCountsResponse:
    """Fetch Clio LEAD_PARTITION leads with list_leads(limit=limit, raise_on_error=True).

    Scope decision: ALL stages present in the Clio lead store are included
    (no WIP-only filter); terminal stages won and not_interested remain included
    when present, so total equals the sum of all per-stage counts.
    Empty input returns an empty stages list and total 0.
    Fail-soft Clio/list_leads errors logged via logger.error and degrade to
    empty aggregation.
    """
    try:
        leads = await list_leads(limit=limit, raise_on_error=True)
    except Exception as exc:  # noqa: BLE001 — stage aggregation degrades fail-soft
        logger.error("Failed to build stage counts: %s", exc)
        return StageCountsResponse(stages=[], total=0)
    counts_by_stage: dict[str, int] = {}
    for lead in leads:
        stage = getattr(lead, "state", None) or "discovery"
        counts_by_stage[stage] = counts_by_stage.get(stage, 0) + 1

    entries = [
        StageCount(stage=stage, count=count) for stage, count in counts_by_stage.items()
    ]
    return StageCountsResponse(stages=entries, total=sum(item.count for item in entries))
