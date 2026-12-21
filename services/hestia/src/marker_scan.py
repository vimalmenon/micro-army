import logging
import os
import subprocess

from code_markers import MARKERS, SUPPRESSION_MARKERS
from config import settings

logger = logging.getLogger(__name__)

REPOS = ("micro-army", "web")
MAX_MARKERS = 100


def build_marker_counts(markers: list[dict], suppressions: list[dict]) -> dict:
    by_marker = {marker: 0 for marker in MARKERS}
    by_suppression = {marker: 0 for marker in SUPPRESSION_MARKERS}
    by_repo = {repo: {"real": 0, "suppressed": 0} for repo in REPOS}
    for marker in markers:
        name = str(marker.get("marker", ""))
        by_marker[name] = by_marker.get(name, 0) + 1
        repo = str(marker.get("repo", ""))
        by_repo.setdefault(repo, {"real": 0, "suppressed": 0})["real"] += 1
    for suppression in suppressions:
        name = str(suppression.get("marker", ""))
        by_suppression[name] = by_suppression.get(name, 0) + 1
        repo = str(suppression.get("repo", ""))
        by_repo.setdefault(repo, {"real": 0, "suppressed": 0})["suppressed"] += 1
    return {
        "real": len(markers),
        "suppressed": len(suppressions),
        "by_marker": by_marker,
        "by_suppression": by_suppression,
        "by_repo": by_repo,
    }


def _scan_terms(
    repo_root: str | None, terms: tuple[str, ...], *, word_boundary: bool
) -> list[dict]:
    repo_root = repo_root or settings.code_analysis_cache_dir
    if not os.path.isdir(repo_root):
        return []

    markers = []
    seen = set()
    for repo in REPOS:
        path = os.path.join(repo_root, repo)
        for marker in terms:
            if len(markers) >= MAX_MARKERS:
                return markers
            try:
                result = subprocess.run(
                    [
                        "grep",
                        "-rnwF" if word_boundary else "-rnF",
                        "--include=*.py",
                        "--include=*.ts",
                        "--include=*.tsx",
                        "-m",
                        "10",
                        "--exclude=marker_scan.py",
                        "--exclude=code_analysis.py",
                        "--exclude=code_markers.py",
                        "--exclude=test_*.py",
                        "--exclude=*.test.ts",
                        "--exclude=*.test.tsx",
                        "--",
                        marker,
                        path,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError):
                continue

            for line in result.stdout.splitlines():
                try:
                    file_path, line_number, text = line.split(":", 2)
                    line_number = int(line_number)
                    relative_file = os.path.relpath(file_path, repo_root)
                except (ValueError, TypeError):
                    continue

                if word_boundary and any(
                    token in text for token in SUPPRESSION_MARKERS
                ):
                    continue

                key = (relative_file, line_number)
                if key in seen:
                    continue

                seen.add(key)
                markers.append(
                    {
                        "repo": repo,
                        "file": relative_file,
                        "line": line_number,
                        "marker": marker,
                        "text": text.strip()[:200],
                    }
                )
                if len(markers) >= MAX_MARKERS:
                    return markers

    return markers


def scan_markers(repo_root: str | None = None) -> list[dict]:
    return _scan_terms(repo_root, MARKERS, word_boundary=True)


def scan_suppressions(repo_root: str | None = None) -> list[dict]:
    return _scan_terms(repo_root, SUPPRESSION_MARKERS, word_boundary=False)


def marker_story_title(marker: dict) -> str:
    return f"Resolve {marker['marker']} in {marker['file']}:{marker['line']}"


def marker_story_description(marker: dict) -> str:
    return (
        f"{marker['text']}\n"
        f"Location: {marker['file']}:{marker['line']}\n\n"
        "Surfaced by code analysis (COM-785). Resolve or convert into tracked work; "
        "annotate if intentional."
    )


def dedupe_markers(markers: list[dict], backlog: list[dict]) -> list[dict]:
    titles = {" ".join(item["title"].split()).casefold() for item in backlog}
    return [
        marker
        for marker in markers
        if " ".join(marker_story_title(marker).split()).casefold() not in titles
    ]


async def emit_marker_stories(
    backlog: list[dict], repo_root: str | None = None, limit: int = 10
) -> dict:
    markers = scan_markers(repo_root)
    remaining = dedupe_markers(markers, backlog)
    created = []

    from po import create_story

    for marker in remaining[:limit]:
        try:
            result = await create_story(
                marker_story_title(marker),
                marker_story_description(marker),
                3,
            )
            created.append(
                {
                    "identifier": result.get("identifier"),
                    "title": marker_story_title(marker),
                }
            )
        except Exception:
            logger.error("failed to create marker story", exc_info=True)

    return {
        "scanned": len(markers),
        "created": created,
        "skipped_existing": len(markers) - len(remaining),
    }
