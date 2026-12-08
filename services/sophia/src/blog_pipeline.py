"""Blog post pipeline — phased advance + revise/enhance orchestration."""

from athena_client import UpstreamError
from blog_writer import (
    generate_blog_enhancement,
    generate_blog_metadata,
    generate_blog_outline,
    generate_blog_post,
    generate_blog_revision,
    research_brief,
)
from content_store import update_item
from phases import next_phase
from search_client import search


async def advance(item: dict) -> dict:
    """Run the LLM work for the next phase and persist the updated item."""
    current = item["phase"]
    nxt = next_phase(current)
    if nxt is None:
        raise UpstreamError(f"cannot advance from phase {current}")

    if current == "idea":
        sources = await search(item["topic"])
        brief = await research_brief(item["topic"], item.get("angle", ""), sources)
        return await update_item(item["id"], phase="research", brief=brief, sources=sources)
    if current == "research":
        outline = await generate_blog_outline(
            item["topic"], item.get("angle", ""), item.get("sources", []), item.get("brief")
        )
        return await update_item(item["id"], phase="outline", outline=outline)
    if current == "outline":
        draft = await generate_blog_post(
            item["topic"],
            item.get("angle", ""),
            item.get("outline", []),
            item.get("sources", []),
            audience=item.get("audience", "general"),
            length=item.get("length") or "800-1200 words",
            tone=item.get("tone", "professional"),
            brief=item.get("brief"),
        )
        return await update_item(item["id"], phase="draft", draft=draft)
    if current == "draft":
        return await update_item(item["id"], phase="revise")
    if current == "revise":
        metadata = await generate_blog_metadata(
            item["topic"], item.get("outline", []), item.get("sources", [])
        )
        return await update_item(item["id"], phase="ready", metadata=metadata)
    if current == "ready":
        return await update_item(item["id"], phase="done")
    raise UpstreamError(f"no advance handler for phase {current}")


async def revise(item: dict, scope: str, keep_sections: list[str]) -> dict:
    if not item.get("draft"):
        raise UpstreamError("no draft to revise")
    revised = await generate_blog_revision(
        item["topic"],
        item["draft"],
        item.get("outline", []),
        scope or item.get("angle", ""),
        keep_sections,
        item.get("sources", []),
        audience=item.get("audience", "general"),
        length=item.get("length") or "800-1200 words",
        tone=item.get("tone", "professional"),
    )
    return await update_item(item["id"], draft=revised, phase="revise")


async def enhance(item: dict, instruction: str) -> dict:
    if not item.get("draft"):
        raise UpstreamError("no draft to enhance")
    enhanced = await generate_blog_enhancement(
        item["topic"],
        item["draft"],
        item.get("outline", []),
        instruction,
        item.get("sources", []),
        audience=item.get("audience", "general"),
        length=item.get("length") or "800-1200 words",
        tone=item.get("tone", "professional"),
    )
    return await update_item(item["id"], draft=enhanced, phase="revise")
