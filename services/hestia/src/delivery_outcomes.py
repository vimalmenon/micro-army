"""Fail-soft adapters from delivery signals to the agent outcome log."""

import asyncio
import logging
import re
from collections.abc import Mapping
from urllib.parse import quote

from agent_outcomes import absolute_links, record_outcome
from fail_soft import fail_soft
from release_notes import GITHUB_OWNER
from story_states import ACTIVE_STATES, TERMINAL_STATES, normalize_state

ADMIN_URL = "https://admin.completeautomate.com"
_STORY_ID = re.compile(r"\b[A-Z][A-Z0-9]*-\d+\b", re.IGNORECASE)
logger = logging.getLogger(__name__)
CAPTURE_TIMEOUT = 0.5


async def _capture(**fields) -> dict | None:
    try:
        return await asyncio.wait_for(record_outcome(**fields), CAPTURE_TIMEOUT)
    except Exception as exc:
        logger.warning(
            "Could not capture %s for %s: %r",
            fields["signal"],
            fields.get("story_id") or fields["source"],
            exc,
        )
        return None


async def _capture_many(rows: list[dict]) -> list[dict]:
    unique: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        key = (row["agent_id"], row.get("story_id") or row["source"], row["signal"])
        unique.setdefault(key, row)
    results = await asyncio.gather(*(_capture(**row) for row in unique.values()))
    return [result for result in results if result is not None]


def _story_url(identifier: str) -> str:
    return f"{ADMIN_URL}/stories/{quote(identifier, safe='')}"


@fail_soft(level=logging.WARNING)
async def capture_qa_outcome(review: dict, *, agent_id: str) -> dict | None:
    identifier, verdict = review["identifier"], review["verdict"]
    if verdict not in ("pass", "fail"):
        raise ValueError("QA outcome requires a pass or fail verdict")
    story_url = _story_url(identifier)
    links = absolute_links(review.get("evidence") or ())
    return await _capture(
        agent_id=agent_id,
        source=identifier,
        signal=f"qa_{verdict}",
        story_id=identifier,
        timestamp=review["reviewed_at"],
        evidence=(review.get("findings") or f"QA {verdict}")[:300],
        evidence_links=[*links, story_url],
        details={"reviewer": review.get("reviewer", "")},
    )


capture_qa_verdict = capture_qa_outcome


def detect_lifecycle_outcomes(
    issues: list, history: list, *, day: str | None = None
) -> list[dict]:
    urls = {
        issue["identifier"]: issue.get("url")
        for issue in issues
        if isinstance(issue, Mapping) and isinstance(issue.get("identifier"), str)
    }
    rows = []
    for event in history:
        if not isinstance(event, Mapping) or event.get("field") != "state":
            continue
        identifier, at = event.get("issue_id"), event.get("at")
        if not isinstance(identifier, str) or not identifier or not isinstance(at, str):
            continue
        if day is not None and at[:10] != day:
            continue
        if normalize_state(event.get("old_value")) != "Done":
            continue
        state = normalize_state(event.get("new_value"))
        if state in ACTIVE_STATES:
            signal = "story_reopened"
        elif state in TERMINAL_STATES and state != "Done":
            signal = "story_dropped"
        else:
            continue
        story_url = _story_url(identifier)
        rows.append(
            {
                "agent_id": "product-owner",
                "source": identifier,
                "signal": signal,
                "story_id": identifier,
                "timestamp": at,
                "evidence": f"Done -> {state}",
                "evidence_links": absolute_links((story_url, urls.get(identifier))),
                "details": {"old_state": "Done", "new_state": state},
            }
        )
    return rows


@fail_soft(default=list, level=logging.WARNING)
async def capture_lifecycle_outcomes(
    issues: list, history: list, *, day: str
) -> list[dict]:
    return await _capture_many(detect_lifecycle_outcomes(issues, history, day=day))


@fail_soft(default=list, level=logging.WARNING)
async def capture_retro_digest(report: dict) -> list[dict]:
    day = report["day"]
    story_id = f"retro:{day}"
    counts = {
        key: report.get(key, 0)
        for key in ("completed", "groomed", "qa_pass", "qa_fail")
    }
    summary = ", ".join(f"{key}={value}" for key, value in counts.items())
    return await _capture_many(
        [
            {
                "agent_id": agent_id,
                "source": story_id,
                "signal": "retro_digest",
                "story_id": story_id,
                "timestamp": f"{day}T00:00:00+00:00",
                "evidence": f"Retro {day}: {summary}",
                "evidence_links": [f"{ADMIN_URL}/stories/retro"],
                "details": counts,
            }
            for agent_id in ("product-owner", "oracle")
        ]
    )


capture_digest_outcomes = capture_retro_digest


def classify_pr(release: Mapping) -> dict:
    repo, number, title = release["repo"], release["number"], release["title"]
    links = absolute_links((release.get("html_url"),))
    url = (
        links[0] if links else f"https://github.com/{GITHUB_OWNER}/{repo}/pull/{number}"
    )
    reverted = title.casefold().startswith("revert")
    story = _STORY_ID.search(title)
    action = "Reverted" if reverted else "Merged"
    return {
        "agent_id": "code-analyst",
        "source": url,
        "signal": "pr_reverted" if reverted else "pr_merged",
        "story_id": story.group().upper() if story else None,
        "timestamp": release["merged_at"],
        "evidence": f"{action} PR #{number} in {repo}: {title}"[:300],
        "evidence_links": [url],
        "details": {"repo": repo, "number": number},
    }


@fail_soft(default=list, level=logging.WARNING)
async def capture_pr_outcomes(releases: list[dict]) -> list[dict]:
    rows = []
    for release in releases:
        try:
            rows.append(classify_pr(release))
        except Exception as exc:
            logger.warning("Could not classify PR outcome: %r", exc)
    return await _capture_many(rows)


capture_pr_merged_reverted = capture_pr_outcomes
