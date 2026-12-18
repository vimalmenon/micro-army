"""Lead stage aggregation over the Clio LEAD_PARTITION store."""

from __future__ import annotations

import logging

from models import StageCount, StageCountResponse
from store import list_leads

logger = logging.getLogger(__name__)


async def build_stage_counts(limit: int = 1000) -> StageCountResponse:
    """Fetch Clio LEAD_PARTITION leads with list_leads(limit=limit, raise_on_error=True).

    Aggregate by stage and return a StageCountResponse with StageCount entries
    and their total. An empty store returns an empty counts list and a total of 0.
    Fail-soft: Clio/list_leads errors are logged via logger.error and degrade to
    an empty aggregation (empty counts list, total 0) instead of raising.
    """
    try:
        leads = await list_leads(limit=limit, raise_on_error=True)
    except Exception as exc:  # noqa: BLE001 — stage aggregation degrades fail-soft
        logger.error("Failed to build stage counts: %s", exc)
        return StageCountResponse(counts=[], total=0)
    counts_by_stage: dict[str, int] = {}
    for lead in leads:
        stage = getattr(lead, "state", None) or "discovery"
        counts_by_stage[stage] = counts_by_stage.get(stage, 0) + 1

    counts = [
        StageCount(stage=stage, count=count) for stage, count in counts_by_stage.items()
    ]
    return StageCountResponse(counts=counts, total=sum(item.count for item in counts))
