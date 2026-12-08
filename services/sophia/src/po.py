"""AI Product Owner — suggestion orchestration (S2.1 + S2.2).

Suggests the next story to pick up and proposes improvements, by feeding the
Linear backlog (and wiki) to the LLM. Propose-only — nothing is auto-created.
"""

import logging

from linear_client import get_backlog
from pythia_client import generate_text

logger = logging.getLogger(__name__)

# States that mean a story is no longer actionable.
_DONE_STATES = {"Done", "Canceled", "Duplicate", "Archived"}

_PRIORITY_LABELS = {0: "None", 1: "Urgent", 2: "High", 3: "Medium", 4: "Low"}


def _active_stories(items: list[dict]) -> list[dict]:
    """Filter to actionable stories (have a parent = not an epic) and sort by priority."""
    stories = [i for i in items if i.get("parent")]
    stories = [s for s in stories if (s.get("state") or "") not in _DONE_STATES]
    stories.sort(
        key=lambda s: (
            s.get("priority") if s.get("priority") is not None else 99,
            s.get("identifier") or "",
        )
    )
    return stories


def _backlog_text(items: list[dict]) -> str:
    lines = []
    for s in items:
        pri = s.get("priority")
        label = _PRIORITY_LABELS.get(pri if isinstance(pri, int) else -1, "?")
        epic = s.get("parent") or "—"
        lines.append(f"- [{label}] {s.get('identifier')} — {s.get('title')} (epic {epic})")
    return "\n".join(lines)


async def suggest_next(limit: int = 5) -> dict:
    """Suggest the next story to pick up, with LLM reasoning."""
    backlog = await get_backlog()
    active = _active_stories(backlog)[:limit]
    if not active:
        return {"recommendation": "No unstarted stories in the backlog.", "backlog": []}

    prompt = (
        "You are a product owner for the Complete Automate platform. Here are the "
        "highest-priority unstarted stories in the backlog:\n\n"
        f"{_backlog_text(active)}\n\n"
        "Recommend which story to pick up next and why, in 2-3 sentences. Consider "
        "priority, dependencies, and build sequencing. Reference story identifiers."
    )
    recommendation = await generate_text(prompt)

    backlog_out = [
        {
            "identifier": s.get("identifier"),
            "title": s.get("title"),
            "priority": s.get("priority"),
            "epic": s.get("parent"),
        }
        for s in active
    ]
    return {"recommendation": recommendation, "backlog": backlog_out}


async def suggest_improvements() -> dict:
    """Propose improvements (features/fixes/doc gaps) from the backlog. Propose-only."""
    backlog = await get_backlog()
    active = _active_stories(backlog)

    prompt = (
        "You are a product owner for the Complete Automate platform (admin dashboard + "
        "microservices + homelab). Here is the current backlog:\n\n"
        f"{_backlog_text(active[:20])}\n\n"
        "Propose 3-5 concrete improvements: new features, fixes, or documentation gaps. "
        "Be specific and actionable (one line each). Propose only — do not implement."
    )
    improvements = await generate_text(prompt)
    return {"improvements": improvements}
