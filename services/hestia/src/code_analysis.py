"""Apollo code-analysis agent."""

import json
import logging
import os
import subprocess
from datetime import datetime, timezone

import linear_client
import pythia_client
from clio_client import get_item, put_item, query_items
from config import settings
from oracle import _append_knowledge

logger = logging.getLogger(__name__)

CODE_ANALYSIS_APP = "code-analysis"
AGENT_NAME = "Apollo"

SYSTEM_PROMPT = (
    'You are Apollo, the Complete Automate code-analysis agent. Given a story and grep '
    'results from the real repositories, return a STRICT JSON object with exactly these '
    'keys: {"affected_files": [...], "risk": "low|medium|high", "effort": "S|M|L", '
    '"notes": "...", "standards": [...]}. Standards is a list of short strings naming '
    'the code conventions detected in the affected files (empty list when none detected). '
    'Ground every field in the code shown. Return only the JSON object, '
    "no prose, no markdown fences."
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
            char.lower() if char.isalnum() or char in "_-" else " "
            for char in token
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
        if (
            not settings.code_analysis_repo_root
            or not os.path.isdir(settings.code_analysis_repo_root)
        ):
            code_evidence = (
                "(no local repo checkout available; "
                "set CODE_ANALYSIS_REPO_ROOT)"
            )

    prompt = (
        "Story:\n"
        f"{text[:4000]}\n\n"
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
