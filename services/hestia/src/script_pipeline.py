"""YouTube script pipeline — phased advance + revise/enhance orchestration."""

import logging

from athena_client import UpstreamError
from content_store import update_item
from phases import next_phase
from script_writer import (
    generate_enhancement,
    generate_metadata,
    generate_outline,
    generate_revision,
    generate_script_text,
    research_brief,
)
from search_client import search
from step_store import list_steps, validate_ordering, validate_steps

logger = logging.getLogger(__name__)


async def advance(item: dict) -> dict:
    """Run the LLM work for the next phase and persist the updated item."""
    current = item["phase"]
    nxt = next_phase(current)
    if nxt is None:
        raise UpstreamError(f"cannot advance from phase {current}")

    if current == "idea":
        sources = await search(item["topic"])
        brief = await research_brief(item["topic"], item.get("angle", ""), sources)
        return await update_item(
            item["id"], phase="research", brief=brief, sources=sources
        )
    if current == "research":
        try:
            steps = await list_steps()
        except Exception:
            steps = []
        steps, invalid_steps = validate_steps(steps)
        for step in invalid_steps:
            logger.warning(
                "dropping invalid workflow step %s: %s",
                step.get("name", step.get("id", "<unknown>")),
                "; ".join(step["errors"]),
            )
        for ordering_error in validate_ordering(steps):
            logger.warning("workflow step ordering issue: %s", ordering_error)
        outline = await generate_outline(
            item["topic"], [], item.get("sources", []), item.get("brief"), steps=steps
        )
        return await update_item(item["id"], phase="outline", outline=outline)
    if current == "outline":
        try:
            steps = await list_steps()
        except Exception:
            steps = []
        steps, invalid_steps = validate_steps(steps)
        for step in invalid_steps:
            logger.warning(
                "dropping invalid workflow step %s: %s",
                step.get("name", step.get("id", "<unknown>")),
                "; ".join(step["errors"]),
            )
        for ordering_error in validate_ordering(steps):
            logger.warning("workflow step ordering issue: %s", ordering_error)
        draft = await generate_script_text(
            item["topic"],
            [],
            item.get("outline", []),
            item.get("sources", []),
            audience=item.get("audience", "general"),
            length=item.get("length") or "8-10 minutes",
            tone=item.get("tone", "professional"),
            brief=item.get("brief"),
            steps=steps,
        )
        return await update_item(item["id"], phase="draft", draft=draft)
    if current == "draft":
        return await update_item(item["id"], phase="revise")
    if current == "revise":
        metadata = await generate_metadata(
            item["topic"], item.get("outline", []), item.get("sources", [])
        )
        return await update_item(item["id"], phase="ready", metadata=metadata)
    if current == "ready":
        return await update_item(item["id"], phase="done")
    raise UpstreamError(f"no advance handler for phase {current}")


async def revise(item: dict, scope: str, keep_sections: list[str]) -> dict:
    if not item.get("draft"):
        raise UpstreamError("no draft to revise")
    revised = await generate_revision(
        item["topic"],
        item["draft"],
        item.get("outline", []),
        scope,
        [],
        keep_sections,
        item.get("sources", []),
        audience=item.get("audience", "general"),
        length=item.get("length") or "8-10 minutes",
        tone=item.get("tone", "professional"),
    )
    return await update_item(item["id"], draft=revised, phase="revise")


async def enhance(item: dict, instruction: str) -> dict:
    if not item.get("draft"):
        raise UpstreamError("no draft to enhance")
    enhanced = await generate_enhancement(
        item["topic"],
        item["draft"],
        item.get("outline", []),
        instruction,
        item.get("sources", []),
        audience=item.get("audience", "general"),
        length=item.get("length") or "8-10 minutes",
        tone=item.get("tone", "professional"),
    )
    return await update_item(item["id"], draft=enhanced, phase="revise")
