"""Lead stage aggregation over the Clio LEAD_PARTITION store."""

from __future__ import annotations

from models import StageCount, StageCountResponse
from store import list_leads


async def build_stage_counts(limit: int = 1000) -> StageCountResponse:
    """Fetch Clio LEAD_PARTITION leads with list_leads(limit=limit, raise_on_error=True).

    Aggregate by stage and return a StageCountResponse with StageCount entries
    and their total. An empty store returns an empty counts list and a total of 0.
    """
    leads = await list_leads(limit=limit, raise_on_error=True)
    counts_by_stage: dict[str, int] = {}
    for lead in leads:
        stage = getattr(lead, "state", None) or "discovery"
        counts_by_stage[stage] = counts_by_stage.get(stage, 0) + 1

    counts = [
        StageCount(stage=stage, count=count) for stage, count in counts_by_stage.items()
    ]
    return StageCountResponse(counts=counts, total=sum(item.count for item in counts))
