"""Admin approval for scope allocation proposals."""

from scope_allocation_job import ALLOCATION_NAMES, _get_proposal, mark_proposal_status
from scope_profiles import set_allocations


async def apply_proposal(proposal_id: str) -> dict:
    proposal = await _get_proposal(proposal_id)
    if proposal.get("status") != "pending":
        raise ValueError(f"proposal {proposal_id} is not pending")
    try:
        proposed = {name: int(proposal["proposed"][name]) for name in ALLOCATION_NAMES}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"proposal {proposal_id} has a malformed proposed map"
        ) from exc
    await set_allocations(proposed, actor="admin")
    return await mark_proposal_status(proposal_id, "applied")
