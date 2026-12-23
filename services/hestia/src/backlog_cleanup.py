"""Backlog hygiene: detect duplicate stories, reprioritize by focus, prune dupes (COM-829).

Conservative by design — the cleanup is DESTRUCTIVE (deletes stories), so every
guard defaults to the safe side:
- Only Backlog/Todo/Ready leaf stories (parent is set and no child parent ids)
  are ever deletion candidates.
- Never touches In Progress / Done / Canceled / Blocked / Archived / Duplicate / epics (parent is None).
- Only deletes HIGH-confidence duplicates (token overlap >= min_score) and only the
  non-canonical copy (keeps the lowest identifier as canonical).
- Deletions are capped (max_delete) and dry-run-first (dry_run=True default).
"""

import logging

import oracle
from issue_client import delete_issue, get_backlog, update_priority
from po import _is_duplicate_title, _normalize_title_tokens, get_focus
from story_states import DELETABLE_STATES

logger = logging.getLogger(__name__)

DEFAULT_MIN_SCORE = 0.75
DEFAULT_MAX_DELETE = 5


def _token_overlap_ratio(a: str, b: str) -> float:
    """Return shared significant-token coverage, or zero for short titles."""
    tokens_a = _normalize_title_tokens(a)
    tokens_b = _normalize_title_tokens(b)
    if len(tokens_a) < 2 or len(tokens_b) < 2:
        return 0.0
    return len(tokens_a & tokens_b) / max(1, min(len(tokens_a), len(tokens_b)))


# Generic words that appear in focus prose but do NOT identify a topic. Stripped
# before focus-matching so a focus like "Chatbot UI + API … admin.completeautomate.com"
# matches on "chatbot" — not on "com"/"ui"/"api"/"dashboard".
_FOCUS_NOISE_TOKENS = {
    # URL / host fragments
    "com",
    "completeautomate",
    "www",
    "http",
    "https",
    "org",
    "net",
    "io",
    # generic UI / platform nouns
    "ui",
    "api",
    "admin",
    "dashboard",
    "app",
    "apps",
    "system",
    "page",
    "screen",
    "widget",
    "widgets",
    "component",
    "components",
    "feature",
    "features",
    "view",
    "panel",
    "data",
    "flow",
    "flows",
    "section",
    # filler / meta words from focus prose
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "work",
    "works",
    "epic",
    "story",
    "stories",
    "task",
    "tasks",
    "focused",
    "focus",
    "currently",
    "driving",
    "vertical",
    "slice",
    "oracle",
    "business",
    "product",
    "maturing",
    "mature",
    "platform",
    "improving",
    "improve",
    "build",
    "building",
    "workflow",
    "workflows",
}


def _focus_match_tokens(text: str) -> set[str]:
    """Significant tokens of focus text minus generic noise, for topic matching."""
    return _normalize_title_tokens(text) - _FOCUS_NOISE_TOKENS


def is_deletable(story: dict, parent_ids: set[str] | None = None) -> bool:
    """Return whether a story passes the conservative deletion guard."""
    return (
        story.get("state") in DELETABLE_STATES
        and bool(story.get("parent"))
        and (parent_ids is None or str(story.get("identifier") or "") not in parent_ids)
    )


def _candidate_stories(backlog: list[dict]) -> list[dict]:
    """Return active, parented leaf stories eligible for cleanup."""
    parent_ids = {story.get("parent") for story in backlog if story.get("parent")}
    return [story for story in backlog if is_deletable(story, parent_ids)]


def _extract_profile_label(story: dict) -> str:
    """Extract profile from labels (e.g., 'profile:admin' -> 'admin')."""
    labels = story.get("labels") or []
    for label in labels:
        if isinstance(label, str) and label.startswith("profile:"):
            return label[8:]  # len("profile:") == 8
    return "default"


def _bucket_by_profile(candidates: list[dict]) -> dict[str, list[dict]]:
    """Group candidates by their profile label."""
    buckets = {}
    for story in candidates:
        profile = _extract_profile_label(story)
        if profile not in buckets:
            buckets[profile] = []
        buckets[profile].append(story)
    return buckets


def find_duplicate_groups(
    backlog: list[dict], min_score: float = DEFAULT_MIN_SCORE
) -> list[list[dict]]:
    """Find connected duplicate clusters among deletable leaf stories."""
    candidates = _candidate_stories(backlog)
    
    # Bucket by profile to reduce O(n²) comparisons
    buckets = _bucket_by_profile(candidates)
    
    all_groups = []
    for profile, bucket in buckets.items():
        if len(bucket) < 2:
            continue
            
        parents = list(range(len(bucket)))

        def find(index: int) -> int:
            while parents[index] != index:
                parents[index] = parents[parents[index]]
                index = parents[index]
            return index

        def union(left: int, right: int) -> None:
            left_root = find(left)
            right_root = find(right)
            if left_root != right_root:
                parents[right_root] = left_root

        for left in range(len(bucket)):
            for right in range(left + 1, len(bucket)):
                left_title = bucket[left].get("title") or ""
                right_title = bucket[right].get("title") or ""
                score = _token_overlap_ratio(left_title, right_title)
                if score >= min_score:
                    _is_duplicate_title(
                        left_title,
                        [right_title],
                        threshold=min_score,
                    )
                    union(left, right)

        grouped: dict[int, list[dict]] = {}
        for index, story in enumerate(bucket):
            grouped.setdefault(find(index), []).append(story)

        bucket_groups = [group for group in grouped.values() if len(group) >= 2]
        all_groups.extend(bucket_groups)

    all_groups.sort(
        key=lambda group: min(str(story.get("identifier") or "") for story in group)
    )
    return all_groups


async def plan_cleanup(
    backlog: list[dict],
    focus_text: str,
    *,
    dry_run: bool = True,
    min_score: float = DEFAULT_MIN_SCORE,
    max_delete: int = DEFAULT_MAX_DELETE,
) -> dict:
    """Build and optionally execute a conservative backlog cleanup plan."""
    candidates = _candidate_stories(backlog)
    groups = find_duplicate_groups(backlog, min_score=min_score)
    duplicates: list[dict] = []
    keep_identifiers: set[str] = set()

    for group in groups:
        ordered = sorted(group, key=lambda story: str(story.get("identifier") or ""))
        keep = str(ordered[0].get("identifier") or "")
        drops = [str(story.get("identifier") or "") for story in ordered[1:]]
        score = max(
            _token_overlap_ratio(left.get("title") or "", right.get("title") or "")
            for index, left in enumerate(group)
            for right in group[index + 1 :]
        )
        duplicates.append({"keep": keep, "drop": drops, "score": round(score, 2)})
        keep_identifiers.add(keep)

    planned_drops = [
        identifier
        for duplicate in duplicates
        for identifier in duplicate["drop"]
        if identifier not in keep_identifiers
    ]

    focus_tokens = _focus_match_tokens(focus_text)
    reprioritize: list[dict] = []
    for story in candidates:
        # Match on meaningful (noise-stripped) shared tokens only, so generic
        # focus words (ui/api/com/dashboard/oracle) never trigger a bump.
        title_tokens = _focus_match_tokens(story.get("title") or "")
        priority = story.get("priority")
        if len(title_tokens & focus_tokens) >= 2 and priority in {0, 3, 4}:
            reprioritize.append(
                {
                    "identifier": story.get("identifier"),
                    "old": priority,
                    "new": 2,
                    "reason": "matches focus",
                }
            )
            if len(reprioritize) >= 20:
                break

    result: dict = {
        "dry_run": dry_run,
        "scanned": len(candidates),
        "duplicate_groups": len(groups),
        "duplicates": duplicates,
        "deletions_planned": len(planned_drops),
        "deletions_applied": 0,
        "reprioritize": reprioritize,
        "reprioritized_applied": 0,
    }

    if len(planned_drops) > max_delete:
        result["aborted"] = True
        result["reason"] = "planned deletions exceed max_delete"
        return result

    if dry_run:
        return result

    for identifier in planned_drops:
        try:
            response = await delete_issue(identifier)
            if response.get("deleted"):
                result["deletions_applied"] += 1
        except Exception as exc:
            logger.warning("failed to delete backlog story %s: %s", identifier, exc)

    for change in reprioritize:
        try:
            await update_priority(change["identifier"], change["new"])
            result["reprioritized_applied"] += 1
        except Exception as exc:
            logger.warning(
                "failed to reprioritize backlog story %s: %s",
                change["identifier"],
                exc,
            )

    return result


async def run_cleanup(
    dry_run: bool = True,
    min_score: float = DEFAULT_MIN_SCORE,
    max_delete: int = DEFAULT_MAX_DELETE,
) -> dict:
    """Fetch current backlog and focus sources, then run cleanup."""
    backlog = await get_backlog()
    focus_parts: list[str] = []

    try:
        focus_parts.append((await get_focus()) or "")
    except Exception as exc:
        logger.warning("failed to fetch PO focus: %s", exc)

    try:
        focus_parts.append((await oracle.oracle_focus()).get("focus", ""))
    except Exception as exc:
        logger.warning("failed to fetch Oracle focus: %s", exc)

    focus_text = " ".join(part for part in focus_parts if part)
    result = await plan_cleanup(
        backlog,
        focus_text,
        dry_run=dry_run,
        min_score=min_score,
        max_delete=max_delete,
    )
    result["focus_used"] = focus_text.strip()[:200]
    return result
