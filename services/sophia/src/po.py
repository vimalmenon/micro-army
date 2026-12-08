"""AI Product Owner — suggestion orchestration (S2.1 + S2.2).

Suggests the next story to pick up and proposes improvements, by feeding the
Linear backlog (and wiki) to the LLM. Propose-only — nothing is auto-created.
"""

import logging

from athena_client import search_articles
from linear_client import create_issue, get_backlog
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


def _articles_text(articles: list[dict]) -> str:
    lines = []
    for a in articles:
        lines.append(f"# {a.get('id')} — {a.get('title')}\n{a.get('content', '')}")
    return "\n\n".join(lines)


async def detect_drift() -> dict:
    """Detect wiki drift against the backlog. Propose-only — returns findings."""
    articles = await search_articles("complete automate", 5)
    backlog = await get_backlog()
    active = _active_stories(backlog)

    prompt = (
        "You are a documentation reviewer for the Complete Automate platform. "
        "Here are the wiki articles:\n\n"
        f"{_articles_text(articles)}\n\n"
        "And here is the current backlog:\n\n"
        f"{_backlog_text(active[:15])}\n\n"
        "Flag any drift: wiki facts that look stale, services missing from the wiki, "
        "or connections that no longer match the backlog. List each finding as "
        "'ARTICLE — issue -> suggested fix'. If nothing looks stale, say so."
    )
    findings = await generate_text(prompt)
    return {"findings": findings}


async def create_story(
    title: str, description: str = "", priority: int | None = None, parent_id: str | None = None
) -> dict:
    """Create a Linear story from an approved suggestion."""
    return await create_issue(title, description, priority, parent_id)


async def digest() -> dict:
    """Aggregate next + improvements + drift into one digest."""
    next_r = await suggest_next()
    improv_r = await suggest_improvements()
    drift_r = await detect_drift()
    return {
        "next": next_r["recommendation"],
        "improvements": improv_r["improvements"],
        "drift": drift_r["findings"],
    }
