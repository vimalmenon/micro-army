"""Blog post writer — research-grounded outline, post, and metadata generation."""

import json
import logging

from agent_lessons import inject_active_lessons
from athena_client import UpstreamError
from pythia_client import generate_text

logger = logging.getLogger(__name__)

BLOG_AGENT_ID = "blog-writer"
SYSTEM = (
    "You are a professional blog writer. Never invent facts not in the "
    "research — write [needs research] instead of guessing. Cite sources inline as [n]."
)


def _research_context(sources: list[dict]) -> str:
    return "\n\n".join(
        f"[{i}] {s['title']} ({s['url']})\n    {s['content']}"
        for i, s in enumerate(sources, 1)
    )


def _scope_line(scope: str) -> str:
    if not scope:
        return "No specific scope given — balanced, general coverage."
    return f"Scope/angle to satisfy: {scope}"


def _parse_json(raw: str):
    """Parse an LLM JSON reply, tolerating code fences + a leading 'json' word."""
    text = raw.strip().strip("`")
    if text.lower().startswith("json"):
        text = text[4:].strip()
    return json.loads(text)


def _brief_text(brief: dict | None) -> str:
    if not brief:
        return "No research brief — generate from the topic and research directly."
    parts = []
    if brief.get("angle"):
        parts.append(f"Refined angle: {brief['angle']}")
    if brief.get("key_facts"):
        parts.append(f"Key facts:\n{brief['key_facts']}")
    if brief.get("unique"):
        parts.append(f"What makes it distinctive: {brief['unique']}")
    return "\n".join(parts)


async def research_brief(topic: str, angle: str, sources: list[dict]) -> dict:
    prompt = (
        f"Topic: {topic}\nAngle: {angle or '(none given)'}\n\n"
        "Research:\n" + _research_context(sources) + "\n\n"
        "Produce a research brief as a JSON object with these keys:\n"
        '- "key_facts": 3-6 bullet facts from the research (string, newline-separated)\n'
        '- "angle": the refined angle/positioning (string)\n'
        '- "unique": what makes this piece distinctive (1-2 sentences, string)\n'
        "Return ONLY the JSON object."
    )
    raw = await generate_text(prompt, await inject_active_lessons(BLOG_AGENT_ID, SYSTEM))
    try:
        brief = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("research brief parse failed: %r", raw[:200])
        raise UpstreamError("research brief parse failed")
    return brief if isinstance(brief, dict) else {}


async def generate_blog_outline(
    topic: str, scope: str, sources: list[dict], brief: dict | None = None
) -> list[dict]:
    prompt = (
        f"Topic: {topic}\n{_scope_line(scope)}\n\nBrief:\n{_brief_text(brief)}\n\n"
        "Research:\n" + _research_context(sources) + "\n\n"
        "Produce a JSON array of 4-6 outline sections. Each object: "
        '{"title": str, "summary": str, "focus_points": [str], "weight": int 0-10}. '
        "Return ONLY the JSON array."
    )
    raw = await generate_text(prompt, await inject_active_lessons(BLOG_AGENT_ID, SYSTEM))
    try:
        outline = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("blog outline parse failed: %r", raw[:200])
        raise UpstreamError("blog outline parse failed")
    return outline if isinstance(outline, list) else []


async def generate_blog_post(
    topic: str,
    scope: str,
    outline: list[dict],
    sources: list[dict],
    audience: str = "general",
    length: str = "800-1200 words",
    tone: str = "professional",
    brief: dict | None = None,
) -> str:
    prompt = (
        f"Topic: {topic}\nAudience: {audience}\nTarget length: {length}\nTone: {tone}\n"
        f"{_scope_line(scope)}\n\nBrief:\n{_brief_text(brief)}\n\n"
        "Outline:\n" + json.dumps(outline, indent=2) + "\n\n"
        "Research:\n" + _research_context(sources) + "\n\n"
        "Write the complete blog post in Markdown: an engaging intro -> body (one '## ' "
        "section per outline section, weighted by its weight) -> a short conclusion. "
        "Prefix each body section with a '## ' header matching its outline title. "
        "Cite sources inline with [n]."
    )
    return await generate_text(prompt, await inject_active_lessons(BLOG_AGENT_ID, SYSTEM))


def _revise_directive(scope: str) -> str:
    if scope:
        return f"Change the scope to: {scope}"
    return "Refine the post."


async def generate_blog_revision(
    topic: str,
    existing_post: str,
    outline: list[dict],
    scope: str,
    keep_sections: list[str],
    sources: list[dict],
    audience: str = "general",
    length: str = "800-1200 words",
    tone: str = "professional",
) -> str:
    keep = ", ".join(keep_sections) if keep_sections else "none"
    prompt = (
        f"Topic: {topic}\nAudience: {audience}\nTarget length: {length}\nTone: {tone}\n"
        f"{_revise_directive(scope)}\n\n"
        f"Existing post:\n{existing_post}\n\n"
        f"Outline:\n{json.dumps(outline, indent=2)}\n\n"
        "Research:\n" + _research_context(sources) + "\n\n"
        f"Preserve VERBATIM these sections (keep their text unchanged): {keep}\n"
        "Revise the post to match the new scope. Keep the preserved sections unchanged; "
        "rewrite only the others. Return the complete revised post in Markdown, keeping "
        "the '## ' section headers."
    )
    return await generate_text(prompt, await inject_active_lessons(BLOG_AGENT_ID, SYSTEM))


async def generate_blog_enhancement(
    topic: str,
    existing_post: str,
    outline: list[dict],
    instruction: str,
    sources: list[dict],
    audience: str = "general",
    length: str = "800-1200 words",
    tone: str = "professional",
) -> str:
    directive = instruction or "improve clarity, flow, and SEO readability"
    prompt = (
        f"Topic: {topic}\nAudience: {audience}\nTarget length: {length}\nTone: {tone}\n\n"
        f"Existing post:\n{existing_post}\n\n"
        f"Outline:\n{json.dumps(outline, indent=2)}\n\n"
        "Research:\n" + _research_context(sources) + "\n\n"
        f"Enhance the post: {directive}. Keep the same scope, structure, and '## ' section "
        "headers. Return the complete enhanced post in Markdown."
    )
    return await generate_text(prompt, await inject_active_lessons(BLOG_AGENT_ID, SYSTEM))


async def generate_blog_metadata(
    topic: str, outline: list[dict], sources: list[dict]
) -> dict:
    prompt = (
        f"Topic: {topic}\n\nOutline:\n{json.dumps(outline, indent=2)}\n\n"
        "Produce a JSON object with these keys:\n"
        '- "titles": array of 3 catchy blog titles\n'
        '- "description": a meta description (1-2 sentences, SEO-friendly)\n'
        '- "tags": array of 8-12 SEO tags\n'
        '- "slug": a URL-friendly kebab-case slug\n'
        "Return ONLY the JSON object."
    )
    raw = await generate_text(prompt, await inject_active_lessons(BLOG_AGENT_ID, SYSTEM))
    try:
        meta = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("blog metadata parse failed: %r", raw[:200])
        raise UpstreamError("blog metadata parse failed")
    return meta if isinstance(meta, dict) else {}


async def suggest_blog_topics(niche: str) -> list[str]:
    prompt = (
        f"Suggest 5 compelling blog post topics for a blog about: {niche}. "
        "Return ONLY a JSON array of 5 strings."
    )
    raw = await generate_text(prompt, await inject_active_lessons(BLOG_AGENT_ID, SYSTEM))
    try:
        topics = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("blog topic parse failed: %r", raw[:200])
        raise UpstreamError("blog topic parse failed")
    return topics if isinstance(topics, list) else []
