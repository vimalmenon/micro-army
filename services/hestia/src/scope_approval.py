"""Approval and rejection gates for staged Oracle scope simulations."""

import logging
from datetime import datetime, timezone

import oracle_scope
from athena_client import UpstreamError
from clio_client import put_item
from scope_simulation import (
    SCOPE_SIMULATION_APP,
    apply_simulation,
    canonical_diff_hash,
    get_simulation,
)

SCOPE_APPROVAL_AUDIT_APP = "scope-approval-audit"
logger = logging.getLogger(__name__)


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


class ScopeDriftError(ValueError):
    pass


async def approve_simulation(sim_id: str, approver: str = "admin") -> dict:
    """Approve and atomically apply a staged scope simulation."""
    sim = await get_simulation(sim_id)
    if sim is None:
        raise UpstreamError("simulation not found")
    if sim["status"] != "staged":
        raise ValueError(f"simulation is {sim['status']}, not staged")

    current = await oracle_scope.get_scope()
    if int(current["version"]) != int(sim["base_version"]):
        raise ScopeDriftError(
            f"scope drifted since preview (base v{sim['base_version']}, "
            f"current v{current['version']}); re-preview"
        )

    expected_hash = canonical_diff_hash(
        sim["proposed_scope_text"],
        sim["proposed_in_scope"],
        sim["proposed_out_of_scope"],
        sim["base_version"],
    )
    if sim.get("diff_hash") != expected_hash:
        raise ScopeDriftError("scope diff no longer matches the preview; re-preview")

    applied = await apply_simulation(sim_id, updated_by=approver)
    approved_at = _now()
    audit = {
        "id": sim_id,
        "decision": "approved",
        "approver": approver,
        "approved_at": approved_at,
        "diff_hash": expected_hash,
        "applied_version": applied["applied_version"],
        "audit_ref": applied["audit_ref"],
    }
    await put_item(SCOPE_APPROVAL_AUDIT_APP, sim_id, **audit)

    updated = {
        **applied,
        "approver": approver,
        "approved_at": approved_at,
        "diff_hash": expected_hash,
    }
    await put_item(SCOPE_SIMULATION_APP, sim_id, **updated)
    return {**updated, "audit": audit}


async def reject_simulation(
    sim_id: str, approver: str = "admin", reason: str = ""
) -> dict:
    """Reject a staged scope simulation without mutating Oracle scope."""
    sim = await get_simulation(sim_id)
    if sim is None:
        raise UpstreamError("simulation not found")
    if sim["status"] != "staged":
        raise ValueError(f"simulation is {sim['status']}, not staged")

    rejected_at = _now()
    audit = {
        "id": sim_id,
        "decision": "rejected",
        "approver": approver,
        "rejected_at": rejected_at,
        "reason": reason,
    }
    await put_item(SCOPE_APPROVAL_AUDIT_APP, sim_id, **audit)

    updated = {
        **sim,
        "status": "rejected",
        "rejected_by": approver,
        "rejected_at": rejected_at,
        "rejection_reason": reason,
    }
    await put_item(SCOPE_SIMULATION_APP, sim_id, **updated)
    return {**updated, "audit": audit}
