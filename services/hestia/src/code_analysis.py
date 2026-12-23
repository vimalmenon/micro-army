"""Apollo code-analysis agent."""

import asyncio
import json
import logging
import os
import re
import subprocess
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone

import issue_client
import profile_guardrails
import pythia_client
import scope_profiles
from agent_lessons import inject_active_lessons, inject_lessons
from agent_outcomes import SIGNAL_ACCEPTED, SIGNAL_REJECTED
from agent_outcomes import record_feedback_outcome as record_outcome
from athena_client import UpstreamError, get_article
from clio_client import get_item, put_item, query_items
from code_markers import CODE_MARKERS, SUPPRESSION_MARKERS
from config import settings
from fail_soft import fail_soft, fail_soft_call
from oracle import _append_knowledge
from profile_code_context import (
    format_profile_context_prompt,
    profile_code_context,
    resolve_affected_files,
    story_profile,
)

logger = logging.getLogger(__name__)

CODE_ANALYSIS_APP = "code-analysis"
AGENT_ID = "code-analyst"
# POST /vimal/query takes ~18.7s from the Hestia pod for ~5.9k analysis items.
# Allow 60s here without changing the 10s default for other Clio calls.
CODE_ANALYSIS_QUERY_TIMEOUT = 60.0
AGENT_NAME = "Apollo"
GATHER_MARKERS = CODE_MARKERS + SUPPRESSION_MARKERS

SYSTEM_PROMPT = (
    "You are Apollo, the Complete Automate code-analysis agent. Given a story and grep "
    "results from the real repositories, return a STRICT JSON object with exactly these "
    'keys: {"affected_files": [...], "risk": "low|medium|high", "effort": "S|M|L", '
    '"notes": "...", "standards": [...]}. Standards is a list of short strings naming '
    "the code conventions detected in the affected files (empty list when none detected). "
    "For any change touching the admin frontend (React/TSX), you MUST evaluate UI quality: "
    "mobile-friendliness (mobile-first at 375px, no horizontal scroll, responsive grid), "
    "touch targets >= 44px, accessibility (semantic HTML, keyboard, ARIA, AA contrast), and "
    "shared-component reuse — every new component must be generic, composable, and fit the "
    "shared barrel (apps/admin/src/components/ui/index.tsx). When a story introduces repeated "
    "patterns, suggest new component extraction. List any violation as a standard plus a note; "
    "raise risk when a UI change ignores these. Ground every field in the code shown. Return "
    "only the JSON object, no prose, no markdown fences."
)

_STOPWORDS = {
    "about",
    "after",
    "again",
    "also",
    "and",
    "are",
    "because",
    "before",
    "being",
    "between",
    "but",
    "can",
    "could",
    "from",
    "have",
    "into",
    "more",
    "only",
    "other",
    "that",
    "the",
    "their",
    "there",
    "these",
    "this",
    "those",
    "through",
    "under",
    "was",
    "were",
    "what",
    "when",
    "where",
    "which",
    "with",
    "would",
    "your",
}


def _keywords(text: str) -> list[str]:
    tokens: list[str] = []
    for token in text.split():
        cleaned = "".join(
            char.lower() if char.isalnum() or char in "_-" else " " for char in token
        )
        for word in cleaned.split():
            if len(word) > 2 and word not in _STOPWORDS and word not in tokens:
                tokens.append(word)
    return tokens[:10]


def _grep_repos(
    repo_root: str, keywords: list[str], repos: Iterable[str] | None = None
) -> list[str] | None:
    if not repo_root or not keywords:
        return None

    hits: list[str] = []
    inspected = False
    patterns = [arg for keyword in keywords for arg in ("-e", keyword)]
    for repo_name in ("micro-army", "web") if repos is None else repos:
        path = os.path.join(repo_root, repo_name)
        if not os.path.isdir(path):
            continue

        try:
            result = subprocess.run(
                [
                    "grep",
                    "-riF",
                    "--include=*.py",
                    "--include=*.ts",
                    "--include=*.tsx",
                    "-m",
                    "8",
                    *patterns,
                    "--",
                    path,
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.warning("code search failed for %s: %s", path, exc)
            return None
        if result.returncode not in (0, 1):
            logger.warning("code search failed for %s: %s", path, result.stderr)
            return None
        inspected = True
        for line in result.stdout.splitlines():
            parts = line.split(":", 2)
            if len(parts) >= 2:
                hit = f"{parts[0]}:{parts[1]}"
                if hit not in hits and len(hits) < 150:
                    hits.append(hit)

    return hits if inspected else None


def _parse_analysis(raw: str) -> dict:
    try:
        candidate = raw.strip()
        if candidate.startswith("```"):
            candidate = candidate.split("\n", 1)[1] if "\n" in candidate else candidate
            candidate = candidate.rsplit("```", 1)[0]

        payload = json.loads(
            candidate[candidate.index("{") : candidate.rindex("}") + 1]
        )
        return {
            "affected_files": payload.get("affected_files") or [],
            "risk": payload.get("risk") or "medium",
            "effort": payload.get("effort") or "M",
            "notes": payload.get("notes") or "",
            "standards": [str(item) for item in (payload.get("standards") or [])],
        }
    except (ValueError, json.JSONDecodeError, KeyError, TypeError):
        return {
            "affected_files": [],
            "risk": "medium",
            "effort": "M",
            "notes": raw,
            "standards": [],
        }


async def _active_code_context() -> dict | None:
    try:
        info = await scope_profiles.get_active_profile_focus()
    except Exception as exc:
        logger.warning("code_analysis: failed to load active profile focus: %s", exc)
        return None
    if not info or not info.get("profile"):
        return None
    context = profile_code_context(
        info["profile"],
        label=info.get("label"),
        scope_text=info.get("scope_text") or "",
        in_scope=info.get("in_scope"),
        out_of_scope=info.get("out_of_scope"),
    )
    if not context["profile"]:
        return None
    context.update(focus=info.get("focus"), focus_feature=info.get("focus_feature"))
    return context


def _profile_mismatch(context: dict, tagged_profile: str, action: str) -> dict:
    return {
        "affected_files": [],
        "notes": (
            f"Story is tagged for profile '{tagged_profile}' but active profile is "
            f"'{context['profile']}'; {action} refused because the story belongs "
            "to another profile's repository."
        ),
        "profile": context["profile"],
        "story_profile": tagged_profile,
        "profile_mismatch": True,
        "error": "profile_mismatch",
    }


def _normalize_analysis_for_profile(
    result_files: list[str], context: dict, repo_root: str | None
) -> tuple[list[str], list[str]]:
    # Analysis can return a scalar despite the requested JSON schema.
    files = result_files if isinstance(result_files, list) else [str(result_files)]
    resolved = resolve_affected_files(files, context, repo_root=repo_root)
    return resolved["affected_files"], resolved["violations"]


async def analyze_story(
    identifier: str, repo_context: str | None = None, *, require_storage: bool = False
) -> dict:
    story = await issue_client.get_issue(identifier)
    title = story.get("title") or ""
    text = f"{title}\n{story.get('description') or ''}"
    tagged_profile = story_profile(title, story.get("labels"))
    context = await _active_code_context()
    await profile_guardrails.capture_agent_run(
        "code-analyst",
        context["profile"] if context else "",
        focus=(context or {}).get("focus"),
        focus_feature=(context or {}).get("focus_feature"),
        focus_source="profile" if context and context.get("focus") else "none",
        expected_profile=tagged_profile,
    )
    if context and tagged_profile and tagged_profile != context["profile"]:
        return {
            "identifier": identifier,
            "title": title,
            "risk": "medium",
            "effort": "M",
            "standards": [],
            "code_inspected": False,
            **_profile_mismatch(context, tagged_profile, "analysis"),
        }

    if repo_context is not None:
        code_evidence = repo_context
        code_inspected = True
    else:
        hits = await asyncio.to_thread(
            _grep_repos,
            settings.code_analysis_cache_dir,
            _keywords(text),
            context["repos"] if context else None,
        )
        code_evidence = "\n".join(hits or []) or "(no matching code found)"
        code_inspected = hits is not None
        if not code_inspected:
            cache_dir_note = (
                f" at {settings.code_analysis_cache_dir}"
                if settings.code_analysis_cache_dir
                else ""
            )
            code_evidence = (
                f"(code-analysis clone cache empty or unavailable{cache_dir_note}; "
                "set CODE_ANALYSIS_CACHE_DIR to an emptyDir-backed repo checkout)"
            )

    topology_article = await fail_soft_call(
        get_article,
        "homelab-topology",
        default={},
        logger=logger,
        message="code_analysis: failed to load homelab-topology wiki (analyze)",
    )
    topology = (
        (topology_article.get("content") or "")[:4000] if topology_article else ""
    )

    standards_article = await fail_soft_call(
        get_article,
        "coding-standards",
        default={},
        logger=logger,
        message="code_analysis: failed to load coding-standards wiki (analyze)",
    )
    coding_standards = (
        (standards_article.get("content") or "")[:6000] if standards_article else ""
    )

    profile_prompt = format_profile_context_prompt(context) + "\n\n" if context else ""
    prompt = (
        "Story:\n"
        f"{text[:4000]}\n\n"
        f"{profile_prompt}"
        "Coding & UI/mobile standards every change must follow:\n"
        f"{coding_standards or '(standards unavailable)'}\n\n"
        "Cluster / architecture context (where services run, roles, dependencies):\n"
        f"{topology or '(topology unavailable)'}\n\n"
        "Code evidence from the real repositories:\n"
        f"{code_evidence[:8000]}\n\n"
        "Return the requested strict JSON analysis."
    )
    system = await inject_active_lessons(AGENT_ID, SYSTEM_PROMPT)
    raw = await pythia_client.generate_text(prompt, system=system)
    parsed = _parse_analysis(raw)
    result = {
        "identifier": identifier,
        "title": title,
        **parsed,
        "code_inspected": code_inspected,
    }
    if context:
        files, violations = _normalize_analysis_for_profile(
            result["affected_files"], context, settings.code_analysis_cache_dir
        )
        result.update(
            affected_files=files,
            profile=context["profile"],
            story_profile=tagged_profile,
            profile_mismatch=False,
            profile_violations=violations,
        )

    fields = {"analysis": result, "updated_at": datetime.now(timezone.utc).isoformat()}
    if require_storage:
        await put_item(CODE_ANALYSIS_APP, identifier, **fields)
    else:
        await fail_soft_call(
            put_item,
            CODE_ANALYSIS_APP,
            identifier,
            default=None,
            logger=logger,
            message=f"could not store Apollo analysis for {identifier}",
            level=logging.WARNING,
            **fields,
        )

    await fail_soft_call(
        _append_knowledge,
        f"- [apollo] {identifier} — {title}: risk={result['risk']}, effort={result['effort']}, {len(result['affected_files'])} affected files",
        default=None,
        logger=logger,
        message=f"could not push Apollo analysis for {identifier}",
        level=logging.WARNING,
    )

    return result


async def get_analysis(identifier: str) -> dict | None:
    item = await get_item(CODE_ANALYSIS_APP, identifier)
    return item.get("analysis") if item else None


async def list_analyses() -> list[dict]:
    """List stored analyses with a longer timeout for the large Clio app."""
    items = await query_items(CODE_ANALYSIS_APP, timeout=CODE_ANALYSIS_QUERY_TIMEOUT)
    return [
        {"identifier": item.get("id"), **item["analysis"]}
        for item in items
        if isinstance(item.get("analysis"), dict)
    ]


def analysis_line(analysis: dict | None) -> str:
    """One-line code-cost summary for prompt injection; empty when unavailable."""
    if not analysis:
        return ""
    files = len(analysis.get("affected_files") or [])
    risk = analysis.get("risk") or "unknown"
    effort = analysis.get("effort") or "unknown"
    return f"{files} files / {risk} risk / {effort} effort"


@fail_soft(
    default=None,
    logger=logger,
    message="Apollo analysis unavailable",
    level=logging.WARNING,
)
async def analysis_for_story(story: dict, refresh: bool = False) -> dict | None:
    """Return a story's Apollo analysis, reusing the cached result (fail-soft).

    Reads the cached Clio record first; only re-runs the (grep + LLM) analysis
    when no cache exists or `refresh` is True. Never raises — a missing/failed
    analysis returns None so the PO/Oracle keep working.
    """
    identifier = story.get("identifier")
    if not identifier:
        return None
    if not refresh:
        cached = await get_analysis(identifier)
        if cached:
            return cached
    return await analyze_story(identifier)


_REVIEW_SYSTEM_PROMPT = (
    "You are Apollo, the Complete Automate code-analysis agent. Given a DRAFT story "
    "(title + description) and the real coding/UI/mobile/design standards plus cluster "
    "context and code evidence, review the story from BOTH a UI/UX and a technical "
    "perspective and return a STRICT JSON object with exactly these keys: "
    '{"ui_suggestions": [str], "technical_suggestions": [str], '
    '"component_suggestions": [str], '
    '"feasibility": "high|medium|low", "risk": "low|medium|high", '
    '"affected_files": [str], "test_strategy": str, "notes": str}. '
    "UI suggestions cover mobile-friendliness (mobile-first at 375px, no horizontal "
    "scroll), user-friendliness, and design consistency. Technical suggestions cover "
    "affected services/files, feasibility, risk, dependencies, and test strategy. "
    "Component suggestions list new shared components to extract or existing ones to "
    "extend for maximum reusability (every new component must be generic, composable, "
    "and fit the shared barrel apps/admin/src/components/ui/index.tsx). "
    "You are REVIEW-ONLY: do NOT create stories and do NOT set priority. Return only "
    "the JSON object, no prose, no markdown fences."
)


def _parse_review(raw: str) -> dict:
    defaults = {
        "ui_suggestions": [],
        "technical_suggestions": [],
        "component_suggestions": [],
        "feasibility": "medium",
        "risk": "medium",
        "affected_files": [],
        "test_strategy": "",
        "notes": "",
    }
    try:
        candidate = raw.strip()
        if candidate.startswith("```"):
            candidate = candidate.split("\n", 1)[1] if "\n" in candidate else candidate
            candidate = candidate.rsplit("```", 1)[0]

        payload = json.loads(
            candidate[candidate.index("{") : candidate.rindex("}") + 1]
        )
        if not isinstance(payload, dict):
            raise TypeError("review payload is not an object")

        return {
            "ui_suggestions": [
                str(item) for item in (payload.get("ui_suggestions") or [])
            ],
            "technical_suggestions": [
                str(item) for item in (payload.get("technical_suggestions") or [])
            ],
            "component_suggestions": [
                str(item) for item in (payload.get("component_suggestions") or [])
            ],
            "feasibility": (
                payload.get("feasibility")
                if isinstance(payload.get("feasibility"), str)
                else "medium"
            ),
            "risk": (
                payload.get("risk")
                if isinstance(payload.get("risk"), str)
                else "medium"
            ),
            "affected_files": [
                str(item) for item in (payload.get("affected_files") or [])
            ],
            "test_strategy": (
                payload.get("test_strategy")
                if isinstance(payload.get("test_strategy"), str)
                else ""
            ),
            "notes": (
                payload.get("notes") if isinstance(payload.get("notes"), str) else ""
            ),
        }
    except (ValueError, json.JSONDecodeError, KeyError, TypeError):
        defaults["notes"] = raw
        return defaults


async def _load_review_articles() -> dict[str, str]:
    articles: dict[str, str] = {}
    for article_id in (
        "coding-standards",
        "mobile-responsive-standards",
        "design-standards",
        "code-analysis-agent",
    ):
        article = await fail_soft_call(
            get_article,
            article_id,
            default={},
            logger=logger,
            message=f"code_analysis: failed to load {article_id} wiki for review",
        )
        articles[article_id] = (article.get("content") or "")[:6000] if article else ""
    return articles


_PLANNING_BENEFIT_RE = re.compile(r"planning\s+benefit\s*[:：]", re.IGNORECASE)


def has_quantified_planning_benefit(text: str) -> bool:
    """Return True when `text` carries a quantified 'Planning benefit:' line.

    A quantified claim is one whose value contains a digit or a '%' (e.g.
    'cuts triage steps from 10 to 5' or 'reduces setup 20%'). A 'Planning
    benefit:' line with no number and no '%' (vague) returns False, as does
    text with no such line at all.
    """
    if not text:
        return False
    for line in text.splitlines():
        match = _PLANNING_BENEFIT_RE.search(line)
        if not match:
            continue
        value = line[match.end() :]
        if re.search(r"\d", value) or "%" in value:
            return True
    return False


async def review_story(draft_story: dict) -> dict:
    title = (draft_story.get("title") or "").strip()
    description = (draft_story.get("description") or "").strip()
    text = f"{title}\n{description}"
    tagged_profile = story_profile(title, draft_story.get("labels"))
    context = await _active_code_context()
    await profile_guardrails.capture_agent_run(
        "code-analyst",
        context["profile"] if context else "",
        focus=(context or {}).get("focus"),
        focus_feature=(context or {}).get("focus_feature"),
        focus_source="profile" if context and context.get("focus") else "none",
        expected_profile=tagged_profile,
    )
    if context and tagged_profile and tagged_profile != context["profile"]:
        return {
            "ui_suggestions": [],
            "technical_suggestions": [],
            "feasibility": "low",
            "risk": "high",
            "test_strategy": "",
            **_profile_mismatch(context, tagged_profile, "review"),
            **_planning_benefit_fields(text, title),
        }

    articles = await _load_review_articles()
    standards_text = "\n\n".join(
        f"# {article_id}\n{content}" for article_id, content in articles.items()
    )
    standards = standards_text or "(standards unavailable)"

    hits = await asyncio.to_thread(
        _grep_repos,
        settings.code_analysis_cache_dir,
        _keywords(text),
        context["repos"] if context else None,
    )
    code_evidence = "\n".join(hits or []) or "(no code evidence)"

    profile_prompt = format_profile_context_prompt(context) + "\n\n" if context else ""
    prompt = (
        f"Draft story:\n{text[:4000]}\n\n"
        f"{profile_prompt}"
        "Standards (coding, mobile-responsive, design, code-analysis-agent):\n"
        f"{standards}\n\n"
        "Code evidence from the real repositories:\n"
        f"{code_evidence[:8000]}\n\n"
        "Return the requested strict JSON review."
    )
    system = await inject_active_lessons(AGENT_ID, _REVIEW_SYSTEM_PROMPT)
    raw = await pythia_client.generate_text(prompt, system=system)
    result = _parse_review(raw)
    if context:
        files, violations = _normalize_analysis_for_profile(
            result["affected_files"], context, settings.code_analysis_cache_dir
        )
        result.update(
            affected_files=files,
            profile=context["profile"],
            story_profile=tagged_profile,
            profile_mismatch=False,
            profile_violations=violations,
        )
    result.update(_planning_benefit_fields(text, title))
    return result


def _planning_benefit_fields(text: str, title: str) -> dict:
    quantified = has_quantified_planning_benefit(text)
    warning = ""
    if not quantified:
        warning = (
            "Planning benefit not quantified — add a 'Planning benefit:' line with a "
            "measurable outcome (e.g. 'cuts triage steps from 10 to 5' or 'reduces 20%')."
        )
        logger.info(
            "review_story: draft '%s' lacks a quantified Planning benefit", title
        )
    return {
        "planning_benefit_quantified": quantified,
        "planning_benefit_warning": warning,
    }


SUGGESTIONS_APP = "code-suggestions"

_SUGGEST_SYSTEM_PROMPT = (
    "You are Apollo, the Complete Automate code-analysis agent. Given real code "
    "evidence and coding standards, propose NEW improvement stories for the admin "
    "product. Return a STRICT JSON array of story proposals. Each proposal must "
    'have exactly these keys: {"title": str, "description": str, '
    '"planning_benefit": str (a concrete, measurable admin planning benefit), '
    '"affected_files": [str], "risk": "low|medium|high", "effort": "S|M|L", '
    '"rationale": str, "priority_suggestion": int (1-5, 1=Urgent..4=Low, '
    "5=deferrable)}. Ground every affected_file in a real path present in the "
    "evidence. Return only the JSON array, no prose, no markdown fences."
)


@fail_soft(
    default=[],
    logger=logger,
    message="failed to parse LLM suggestion JSON",
    level=logging.ERROR,
)
def _parse_suggestions(raw: str) -> list[dict]:
    candidate = raw.strip()
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()

    parsed = json.loads(candidate)
    return [item for item in parsed if isinstance(item, dict)]


def _normalize_title(title: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else " " for char in title)
    return " ".join(cleaned.split())


def _is_duplicate(title: str, backlog: list[dict]) -> bool:
    normalized = _normalize_title(title)
    candidate_words = {
        word for word in normalized.split() if len(word) > 2 and word not in _STOPWORDS
    }

    for item in backlog:
        backlog_title = _normalize_title(str(item.get("title") or ""))
        if normalized == backlog_title:
            return True

        backlog_words = {
            word
            for word in backlog_title.split()
            if len(word) > 2 and word not in _STOPWORDS
        }
        if (
            candidate_words
            and len(candidate_words & backlog_words) / len(candidate_words) >= 0.6
        ):
            return True

    return False


async def _gather_code_signals(repo_root: str) -> str:
    if not repo_root or not os.path.isdir(repo_root):
        return ""

    markers = GATHER_MARKERS
    sections: list[str] = []
    total_hits = 0

    for repo_name in ("micro-army", "web"):
        path = os.path.join(repo_root, repo_name)
        if not os.path.isdir(path):
            continue

        lines: list[str] = [f"{repo_name}:"]
        try:
            result = subprocess.run(
                ["git", "-C", path, "log", "--oneline", "-10"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            lines.extend(result.stdout.splitlines())
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            pass

        for marker in markers:
            if total_hits >= 200:
                break
            try:
                result = subprocess.run(
                    [
                        "grep",
                        "-riF",
                        "--include=*.py",
                        "--include=*.ts",
                        "--include=*.tsx",
                        "-m",
                        "6",
                        "--",
                        marker,
                        path,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
                continue

            for line in result.stdout.splitlines():
                parts = line.split(":", 2)
                if len(parts) >= 2:
                    lines.append(f"{parts[0]}:{parts[1]}")
                    total_hits += 1
                    if total_hits >= 200:
                        break

        sections.append("\n".join(lines))
        if total_hits >= 200:
            break

    return "\n\n".join(sections) if sections else ""


async def suggest_improvement_stories(
    areas: list[str] | None = None, limit: int = 5
) -> list[dict]:
    article = await fail_soft_call(
        get_article,
        "coding-standards",
        default={},
        logger=logger,
        message="code_analysis: failed to load coding-standards wiki",
    )
    standards = (article.get("content") or "")[:6000] if article else ""

    topology_article = await fail_soft_call(
        get_article,
        "homelab-topology",
        default={},
        logger=logger,
        message="code_analysis: failed to load homelab-topology wiki (suggest_stories)",
    )
    topology = (
        (topology_article.get("content") or "")[:3000] if topology_article else ""
    )

    signals = await _gather_code_signals(settings.code_analysis_cache_dir)

    backlog = await fail_soft_call(
        issue_client.get_backlog,
        default=[],
        logger=logger,
        message="code_analysis: failed to load backlog for suggestions",
    )

    limit = max(0, limit)
    focus = f"Focus areas: {', '.join(areas)}\n\n" if areas else ""
    prompt = (
        "Propose exactly "
        f"{limit} improvement stories grounded in the evidence below. "
        "If either section is empty, state that it is unavailable and return only "
        "grounded proposals, which may be an empty array.\n\n"
        f"{focus}"
        f"Coding standards:\n{standards or '(none available)'}\n\n"
        f"Cluster / service topology:\n{topology or '(none available)'}\n\n"
        f"Real code signals:\n{signals or '(none available)'}\n\n"
        "Return a STRICT JSON array using exactly the keys required by the system "
        "prompt."
    )
    system = await inject_active_lessons(AGENT_ID, _SUGGEST_SYSTEM_PROMPT)
    raw = await pythia_client.generate_text(prompt, system=system)

    proposals: list[dict] = []
    for proposal in _parse_suggestions(raw):
        title = str(proposal.get("title") or "").strip()
        if not title or _is_duplicate(title, backlog):
            continue

        affected_files = proposal.get("affected_files")
        if isinstance(affected_files, list):
            affected_files = [str(path) for path in affected_files]
        elif affected_files:
            affected_files = [str(affected_files)]
        else:
            affected_files = []

        try:
            priority_suggestion = int(proposal.get("priority_suggestion") or 3)
        except (TypeError, ValueError):
            priority_suggestion = 3

        item = {
            "id": f"cs-{uuid.uuid4().hex[:12]}",
            "title": title,
            "description": str(proposal.get("description") or ""),
            "planning_benefit": str(proposal.get("planning_benefit") or ""),
            "affected_files": affected_files,
            "risk": str(proposal.get("risk") or "medium"),
            "effort": str(proposal.get("effort") or "M"),
            "rationale": str(proposal.get("rationale") or ""),
            "priority_suggestion": priority_suggestion,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "created_identifier": None,
        }

        try:
            await put_item(SUGGESTIONS_APP, item["id"], **item)
        except Exception as exc:  # noqa: BLE001 — a persist failure must not crash
            logger.warning("could not store Apollo suggestion %s: %s", item["id"], exc)
        proposals.append(item)

    return proposals[:limit]


async def list_suggestions(status: str | None = None) -> list[dict]:
    items = await query_items(SUGGESTIONS_APP)
    suggestions = [
        {
            "id": item.get("id"),
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
        }
        for item in items
    ]
    if status is not None:
        suggestions = [item for item in suggestions if item.get("status") == status]
    return suggestions


async def accept_suggestion(suggestion_id: str) -> dict:
    item = await get_item(SUGGESTIONS_APP, suggestion_id)
    if item is None:
        raise UpstreamError("suggestion not found")

    identifier = item.get("created_identifier")
    url = item.get("created_url") or item.get("url")
    if not identifier or item.get("status") != "accepted":
        fields = {key: value for key, value in item.items() if key not in {"app", "id"}}
        if not identifier:
            description = f"{item.get('description') or ''}"
            if item.get("planning_benefit"):
                description += f"\n\nPlanning benefit: {item['planning_benefit']}"
            description += "\n\nSuggested by Apollo (code analysis)"
            # po imports code_analysis at load.
            from po import create_story

            priority = max(1, min(4, int(item.get("priority_suggestion") or 3)))
            created = await create_story(item["title"], description, priority)
            identifier, url = created.get("identifier"), created.get("url")
            fields.update(created_identifier=identifier, created_url=url)
        fields["status"] = "accepted"
        await put_item(SUGGESTIONS_APP, suggestion_id, **fields)

    await fail_soft_call(
        record_outcome,
        AGENT_ID,
        suggestion_id,
        SIGNAL_ACCEPTED,
        item.get("title") or identifier or "status: accepted",
        message=f"could not record agent outcome for {suggestion_id}",
        level=logging.WARNING,
    )
    return {"identifier": identifier, "url": url, "suggestion_id": suggestion_id}


async def dismiss_suggestion(suggestion_id: str) -> dict:
    item = await get_item(SUGGESTIONS_APP, suggestion_id)
    if item is None:
        raise UpstreamError("suggestion not found")

    if item.get("status") != "dismissed":
        fields = {key: value for key, value in item.items() if key not in {"app", "id"}}
        fields["status"] = "dismissed"
        await put_item(SUGGESTIONS_APP, suggestion_id, **fields)
    await fail_soft_call(
        record_outcome,
        AGENT_ID,
        suggestion_id,
        SIGNAL_REJECTED,
        item.get("title") or "status: dismissed",
        message=f"could not record agent outcome for {suggestion_id}",
        level=logging.WARNING,
    )
    return {"suggestion_id": suggestion_id, "status": "dismissed"}
