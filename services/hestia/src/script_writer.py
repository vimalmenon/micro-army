"""YouTube script writer — research-grounded outline, script, and metadata generation."""

import json
import logging

from agent_lessons import inject_active_lessons
from athena_client import UpstreamError
from pythia_client import generate_text

logger = logging.getLogger(__name__)

SCRIPT_AGENT_ID = "script-writer"
SYSTEM = (
    "You are a professional YouTube scriptwriter. Never invent facts not in the "
    "research — write [needs research] instead of guessing. Cite sources inline as [n]."
)


def _research_context(sources: list[dict]) -> str:
    return "\n\n".join(
        f"[{i}] {s['title']} ({s['url']})\n    {s['content']}"
        for i, s in enumerate(sources, 1)
    )


def _focus_line(focus_points: list[str]) -> str:
    if not focus_points:
        return "No specific focus points — balanced coverage."
    return (
        "Emphasise these focus points, giving them more depth and screen time: "
        + ", ".join(focus_points)
    )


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


def _steps_context(steps: list[dict]) -> str:
    if not steps:
        return ""
    lines = ["Workflow steps:"]
    for step in steps:
        line = (
            f"- {step.get('name', '')} — {step.get('purpose', '')} "
            f"(outputs: {', '.join(step.get('outputs', []))})"
        )
        if step.get("research_only"):
            line += " [research-only]"
        lines.append(line)
    lines.append(
        "Research-only steps gather inputs and must NOT be narrated as script sections."
    )
    return "\n".join(lines)


# Richer prompt directives for audiences that need a specific framing.
_AUDIENCE_GUIDANCE = {
    "product managers": (
        "Write for product managers: lead with the value proposition and 'why this "
        "matters', frame the topic around product strategy, roadmaps, and stakeholder "
        "communication, and use B2B/tech framing without assuming deep engineering context."
    ),
    "developers": (
        "Write for software developers: include concrete technical detail and "
        "implementation trade-offs."
    ),
    "business owners": (
        "Write for business owners: emphasise ROI, cost, and business outcomes over "
        "technical depth."
    ),
    "beginners": (
        "Write for beginners: define terms, avoid jargon, and explain concepts step by step."
    ),
}


def _audience_guidance(audience: str) -> str:
    return _AUDIENCE_GUIDANCE.get(audience, f"Write for a {audience} audience.")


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
    raw = await generate_text(prompt, await inject_active_lessons(SCRIPT_AGENT_ID, SYSTEM))
    try:
        brief = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("research brief parse failed: %r", raw[:200])
        raise UpstreamError("research brief parse failed")
    return brief if isinstance(brief, dict) else {}


async def generate_outline(
    topic: str,
    focus_points: list[str],
    sources: list[dict],
    brief: dict | None = None,
    steps: list[dict] | None = None,
) -> list[dict]:
    steps_ctx = _steps_context(steps or [])
    section_instruction = (
        "Produce a JSON array of 4-6 outline sections. Each object: "
        '{"title": str, "summary": str, "focus_points": [str], "weight": int 0-10}.'
    )
    if steps_ctx:
        section_instruction += (
            " Produce outline sections ONLY for the non-research-only steps "
            "(the actionable script steps); do NOT add a section for research-only steps."
        )
    prompt = (
        f"Topic: {topic}\n{_focus_line(focus_points)}\n\nBrief:\n{_brief_text(brief)}\n\n"
        + (steps_ctx + "\n\n" if steps_ctx else "")
        + "Research:\n"
        + _research_context(sources)
        + "\n\n"
        + section_instruction
        + " Return ONLY the JSON array."
    )
    raw = await generate_text(prompt, await inject_active_lessons(SCRIPT_AGENT_ID, SYSTEM))
    try:
        outline = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("outline parse failed: %r", raw[:200])
        raise UpstreamError("outline parse failed")
    return outline if isinstance(outline, list) else []


async def generate_script_text(
    topic: str,
    focus_points: list[str],
    outline: list[dict],
    sources: list[dict],
    audience: str = "general",
    length: str = "8-10 minutes",
    tone: str = "professional",
    brief: dict | None = None,
    steps: list[dict] | None = None,
) -> str:
    steps_ctx = _steps_context(steps or [])
    narration_instruction = (
        "Write the complete word-for-word narration: hook (15-30s) -> intro -> body "
        "(one pass per outline section, weighted by the section weight) -> outro -> CTA. "
        "Prefix each body section with a '## ' header matching its outline title. "
        "Cite sources inline with [n]."
    )
    if steps_ctx:
        narration_instruction += (
            " Do not narrate research-only steps; only the actionable steps are spoken."
        )
    prompt = (
        f"Topic: {topic}\nAudience: {audience}\n{_audience_guidance(audience)}\n"
        f"Target length: {length}\nTone: {tone}\n"
        f"{_focus_line(focus_points)}\n\nBrief:\n{_brief_text(brief)}\n\n"
        "Outline:\n"
        + json.dumps(outline, indent=2)
        + "\n\n"
        + (steps_ctx + "\n\n" if steps_ctx else "")
        + "Research:\n"
        + _research_context(sources)
        + "\n\n"
        + narration_instruction
    )
    return await generate_text(prompt, await inject_active_lessons(SCRIPT_AGENT_ID, SYSTEM))


def _revise_directive(scope: str, focus_points: list[str]) -> str:
    if scope:
        return f"Change the scope to: {scope}"
    if focus_points:
        return _focus_line(focus_points)
    return "Refine the narration."


async def generate_revision(
    topic: str,
    existing_script: str,
    outline: list[dict],
    scope: str,
    focus_points: list[str],
    keep_sections: list[str],
    sources: list[dict],
    audience: str = "general",
    length: str = "8-10 minutes",
    tone: str = "professional",
) -> str:
    keep = ", ".join(keep_sections) if keep_sections else "none"
    prompt = (
        f"Topic: {topic}\nAudience: {audience}\n{_audience_guidance(audience)}\n"
        f"Target length: {length}\nTone: {tone}\n"
        f"{_revise_directive(scope, focus_points)}\n\n"
        f"Existing script:\n{existing_script}\n\n"
        f"Outline:\n{json.dumps(outline, indent=2)}\n\n"
        "Research:\n" + _research_context(sources) + "\n\n"
        f"Preserve VERBATIM these sections (keep their text unchanged): {keep}\n"
        "Revise the narration to match the new scope/focus. Keep the preserved "
        "sections unchanged; rewrite only the others. Return the complete revised "
        "narration, keeping the '## ' section headers."
    )
    return await generate_text(prompt, await inject_active_lessons(SCRIPT_AGENT_ID, SYSTEM))


async def generate_enhancement(
    topic: str,
    existing_script: str,
    outline: list[dict],
    instruction: str,
    sources: list[dict],
    audience: str = "general",
    length: str = "8-10 minutes",
    tone: str = "professional",
) -> str:
    directive = instruction or "improve engagement, clarity, and flow"
    prompt = (
        f"Topic: {topic}\nAudience: {audience}\n{_audience_guidance(audience)}\n"
        f"Target length: {length}\nTone: {tone}\n\n"
        f"Existing script:\n{existing_script}\n\n"
        f"Outline:\n{json.dumps(outline, indent=2)}\n\n"
        "Research:\n" + _research_context(sources) + "\n\n"
        f"Enhance the narration: {directive}. Keep the same scope, structure, and "
        "'## ' section headers. Return the complete enhanced narration."
    )
    return await generate_text(prompt, await inject_active_lessons(SCRIPT_AGENT_ID, SYSTEM))


async def generate_metadata(
    topic: str, outline: list[dict], sources: list[dict]
) -> dict:
    prompt = (
        f"Topic: {topic}\n\nOutline:\n{json.dumps(outline, indent=2)}\n\n"
        "Produce a JSON object with these keys:\n"
        '- "titles": array of 3 catchy titles\n'
        '- "description": a YouTube description including the chapter list and source URLs\n'
        '- "tags": array of 8-12 SEO tags\n'
        '- "chapters": array of {"time": "MM:SS", "title": str} derived from the outline\n'
        "Return ONLY the JSON object."
    )
    raw = await generate_text(prompt, await inject_active_lessons(SCRIPT_AGENT_ID, SYSTEM))
    try:
        meta = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("metadata parse failed: %r", raw[:200])
        raise UpstreamError("metadata parse failed")
    return meta if isinstance(meta, dict) else {}


async def suggest_topics(niche: str) -> list[str]:
    prompt = (
        f"Suggest 5 compelling YouTube video topics for a channel about: {niche}. "
        "Return ONLY a JSON array of 5 strings."
    )
    raw = await generate_text(prompt, await inject_active_lessons(SCRIPT_AGENT_ID, SYSTEM))
    try:
        topics = _parse_json(raw)
    except (ValueError, AttributeError):
        logger.error("topic parse failed: %r", raw[:200])
        raise UpstreamError("topic parse failed")
    return topics if isinstance(topics, list) else []
