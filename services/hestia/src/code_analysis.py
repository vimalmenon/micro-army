"""Apollo code-analysis agent."""

import json
import logging
import os
import subprocess
import uuid
from datetime import datetime, timezone

import linear_client
import pythia_client
from athena_client import UpstreamError, get_article
from clio_client import get_item, put_item, query_items
from code_markers import MARKERS
from config import settings
from oracle import _append_knowledge

logger = logging.getLogger(__name__)

CODE_ANALYSIS_APP = "code-analysis"
AGENT_NAME = "Apollo"

SYSTEM_PROMPT = (
    "You are Apollo, the Complete Automate code-analysis agent. Given a story and grep "
    "results from the real repositories, return a STRICT JSON object with exactly these "
    'keys: {"affected_files": [...], "risk": "low|medium|high", "effort": "S|M|L", '
    '"notes": "...", "standards": [...]}. Standards is a list of short strings naming '
    "the code conventions detected in the affected files (empty list when none detected). "
    "For any change touching the admin frontend (React/TSX), you MUST evaluate UI quality: "
    "mobile-friendliness (mobile-first at 375px, no horizontal scroll, responsive grid), "
    "touch targets >= 44px, accessibility (semantic HTML, keyboard, ARIA, AA contrast), and "
    "shared-component reuse — and list any violation as a standard plus a note; raise risk "
    "when a UI change ignores these. Ground every field in the code shown. Return only the "
    "JSON object, no prose, no markdown fences."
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


def _grep_repos(repo_root: str, keywords: list[str]) -> list[str]:
    if not repo_root or not os.path.isdir(repo_root):
        return []

    hits: list[str] = []
    for repo_name in ("micro-army", "web"):
        path = os.path.join(repo_root, repo_name)
        if not os.path.isdir(path):
            continue

        for keyword in keywords:
            if " " in keyword:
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
                        "--",
                        keyword,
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
                    hit = f"{parts[0]}:{parts[1]}"
                    if hit not in hits:
                        hits.append(hit)
                if len(hits) >= 150:
                    return hits

    return hits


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
            "affected_files": payload["affected_files"],
            "risk": payload["risk"],
            "effort": payload["effort"],
            "notes": payload["notes"],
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


async def analyze_story(identifier: str, repo_context: str | None = None) -> dict:
    story = await linear_client.get_issue(identifier)
    title = story.get("title") or ""
    text = f"{title}\n{story.get('description') or ''}"

    if repo_context is not None:
        code_evidence = repo_context
        code_inspected = True
    else:
        hits = _grep_repos(settings.code_analysis_repo_root, _keywords(text))
        code_evidence = "\n".join(hits)
        code_inspected = bool(hits)
        if not settings.code_analysis_repo_root or not os.path.isdir(
            settings.code_analysis_repo_root
        ):
            code_evidence = (
                "(no local repo checkout available; " "set CODE_ANALYSIS_REPO_ROOT)"
            )

    try:
        topology_article = await get_article("homelab-topology")
        topology = (topology_article.get("content") or "")[:4000]
    except Exception as exc:  # noqa: BLE001 — fail-soft on missing wiki
        logger.error(
            "code_analysis: failed to load homelab-topology wiki (analyze), using empty: %s",
            exc,
        )
        topology = ""

    try:
        standards_article = await get_article("coding-standards")
        coding_standards = (standards_article.get("content") or "")[:6000]
    except Exception as exc:  # noqa: BLE001 — fail-soft on missing wiki
        logger.error(
            "code_analysis: failed to load coding-standards wiki (analyze), using empty: %s",
            exc,
        )
        coding_standards = ""

    prompt = (
        "Story:\n"
        f"{text[:4000]}\n\n"
        "Coding & UI/mobile standards every change must follow:\n"
        f"{coding_standards or '(standards unavailable)'}\n\n"
        "Cluster / architecture context (where services run, roles, dependencies):\n"
        f"{topology or '(topology unavailable)'}\n\n"
        "Code evidence from the real repositories:\n"
        f"{code_evidence[:8000]}\n\n"
        "Return the requested strict JSON analysis."
    )
    raw = await pythia_client.generate_text(prompt, system=SYSTEM_PROMPT)
    parsed = _parse_analysis(raw)
    result = {
        "identifier": identifier,
        "title": title,
        **parsed,
        "code_inspected": code_inspected,
    }

    try:
        await put_item(
            CODE_ANALYSIS_APP,
            identifier,
            analysis=result,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as exc:
        logger.warning("could not store Apollo analysis for %s: %s", identifier, exc)

    try:
        await _append_knowledge(
            f"- [apollo] {identifier} — {title}: risk={result['risk']}, "
            f"effort={result['effort']}, "
            f"{len(result['affected_files'])} affected files"
        )
    except Exception as exc:
        logger.warning("could not push Apollo analysis for %s: %s", identifier, exc)

    return result


async def get_analysis(identifier: str) -> dict | None:
    item = await get_item(CODE_ANALYSIS_APP, identifier)
    return item.get("analysis") if item else None


async def list_analyses() -> list[dict]:
    items = await query_items(CODE_ANALYSIS_APP)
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


async def analysis_for_story(story: dict, refresh: bool = False) -> dict | None:
    """Return a story's Apollo analysis, reusing the cached result (fail-soft).

    Reads the cached Clio record first; only re-runs the (grep + LLM) analysis
    when no cache exists or `refresh` is True. Never raises — a missing/failed
    analysis returns None so the PO/Oracle keep working.
    """
    identifier = story.get("identifier")
    if not identifier:
        return None
    try:
        if not refresh:
            cached = await get_analysis(identifier)
            if cached:
                return cached
        return await analyze_story(identifier)
    except Exception as exc:  # noqa: BLE001 — fail-soft by design
        logger.warning("Apollo analysis unavailable for %s: %s", identifier, exc)
        return None


_REVIEW_SYSTEM_PROMPT = (
    "You are Apollo, the Complete Automate code-analysis agent. Given a DRAFT story "
    "(title + description) and the real coding/UI/mobile/design standards plus cluster "
    "context and code evidence, review the story from BOTH a UI/UX and a technical "
    "perspective and return a STRICT JSON object with exactly these keys: "
    '{"ui_suggestions": [str], "technical_suggestions": [str], '
    '"feasibility": "high|medium|low", "risk": "low|medium|high", '
    '"affected_files": [str], "test_strategy": str, "notes": str}. '
    "UI suggestions cover mobile-friendliness (mobile-first at 375px, no horizontal "
    "scroll), user-friendliness, and design consistency. Technical suggestions cover "
    "affected services/files, feasibility, risk, dependencies, and test strategy. "
    "You are REVIEW-ONLY: do NOT create stories and do NOT set priority. Return only "
    "the JSON object, no prose, no markdown fences."
)


def _parse_review(raw: str) -> dict:
    defaults = {
        "ui_suggestions": [],
        "technical_suggestions": [],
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
                payload.get("notes")
                if isinstance(payload.get("notes"), str)
                else ""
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
        try:
            article = await get_article(article_id)
            articles[article_id] = (article.get("content") or "")[:6000]
        except Exception as exc:  # noqa: BLE001 — fail-soft on missing wiki
            logger.error(
                "code_analysis: failed to load %s wiki for review, using empty: %s",
                article_id,
                exc,
            )
            articles[article_id] = ""
    return articles


async def review_story(draft_story: dict) -> dict:
    title = (draft_story.get("title") or "").strip()
    description = (draft_story.get("description") or "").strip()
    text = f"{title}\n{description}"

    articles = await _load_review_articles()
    standards_text = "\n\n".join(
        f"# {article_id}\n{content}" for article_id, content in articles.items()
    )
    standards = standards_text or "(standards unavailable)"

    hits = _grep_repos(settings.code_analysis_repo_root, _keywords(text))
    code_evidence = "\n".join(hits) or "(no code evidence)"

    prompt = (
        f"Draft story:\n{text[:4000]}\n\n"
        "Standards (coding, mobile-responsive, design, code-analysis-agent):\n"
        f"{standards}\n\n"
        "Code evidence from the real repositories:\n"
        f"{code_evidence[:8000]}\n\n"
        "Return the requested strict JSON review."
    )
    raw = await pythia_client.generate_text(prompt, system=_REVIEW_SYSTEM_PROMPT)
    return _parse_review(raw)


SUGGESTIONS_APP = "code-suggestions"

_SUGGEST_SYSTEM_PROMPT = (
    "You are Apollo, the Complete Automate code-analysis agent. Given real code "
    "evidence and coding standards, propose NEW improvement stories for the admin "
    "product. Return a STRICT JSON array of story proposals. Each proposal must "
    'have exactly these keys: {"title": str, "description": str, '
    '"affected_files": [str], "risk": "low|medium|high", "effort": "S|M|L", '
    '"rationale": str, "priority_suggestion": int (1-5, 1=Urgent..4=Low, '
    "5=deferrable)}. Ground every affected_file in a real path present in the "
    "evidence. Return only the JSON array, no prose, no markdown fences."
)


def _parse_suggestions(raw: str) -> list[dict]:
    try:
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
    except Exception as exc:  # noqa: BLE001 — degrade to empty on malformed LLM output
        logger.error(
            "code_analysis: failed to parse LLM suggestion JSON, returning empty: %s",
            exc,
        )
        return []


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

    markers = MARKERS + (
        "noqa",
        "ts-ignore",
        "eslint-disable",
        "type: ignore",
    )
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
    try:
        article = await get_article("coding-standards")
        standards = (article.get("content") or "")[:6000]
    except Exception as exc:  # noqa: BLE001 — fail-soft on missing wiki
        logger.error(
            "code_analysis: failed to load coding-standards wiki, using empty: %s", exc
        )
        standards = ""

    try:
        topology_article = await get_article("homelab-topology")
        topology = (topology_article.get("content") or "")[:3000]
    except Exception as exc:  # noqa: BLE001 — fail-soft on missing wiki
        logger.error(
            "code_analysis: failed to load homelab-topology wiki (suggest_stories), using empty: %s",
            exc,
        )
        topology = ""

    signals = await _gather_code_signals(settings.code_analysis_repo_root)

    try:
        backlog = await linear_client.get_backlog()
    except Exception as exc:  # noqa: BLE001 — fail-soft so suggestions still work
        logger.error(
            "code_analysis: failed to load backlog for suggestions, using empty: %s",
            exc,
        )
        backlog = []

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
    raw = await pythia_client.generate_text(prompt, system=_SUGGEST_SYSTEM_PROMPT)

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

    description = (
        f"{item.get('description') or ''}\n\nSuggested by Apollo (code analysis)"
    )
    from po import create_story  # lazy import — po imports code_analysis at load

    priority = max(1, min(4, int(item.get("priority_suggestion") or 3)))
    created = await create_story(item["title"], description, priority)

    updated = {
        **item,
        "status": "accepted",
        "created_identifier": created.get("identifier"),
    }
    await put_item(
        SUGGESTIONS_APP,
        suggestion_id,
        **{key: value for key, value in updated.items() if key not in {"app", "id"}},
    )

    return {
        "identifier": created.get("identifier"),
        "url": created.get("url"),
        "suggestion_id": suggestion_id,
    }


async def dismiss_suggestion(suggestion_id: str) -> dict:
    item = await get_item(SUGGESTIONS_APP, suggestion_id)
    if item is None:
        raise UpstreamError("suggestion not found")

    updated = {**item, "status": "dismissed"}
    await put_item(
        SUGGESTIONS_APP,
        suggestion_id,
        **{key: value for key, value in updated.items() if key not in {"app", "id"}},
    )
    return {"suggestion_id": suggestion_id, "status": "dismissed"}
