"""Duplicate and near-duplicate detection for backlog story titles.

Flags potential duplicates when creating stories by comparing the new title
against existing backlog titles using fuzzy matching (token overlap, substring
containment, and normalized similarity).
"""

import re
import string
from typing import Iterable


def _normalize(title: str) -> str:
    """Lowercase, strip punctuation and extra whitespace."""
    title = title.lower()
    title = title.translate(str.maketrans("", "", string.punctuation))
    return re.sub(r"\s+", " ", title).strip()


def _tokens(title: str) -> set[str]:
    """Split a normalized title into a set of meaningful tokens."""
    normalized = _normalize(title)
    if not normalized:
        return set()
    # Filter out very short tokens (articles, prepositions)
    return {t for t in normalized.split() if len(t) > 2}


def _jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Compute Jaccard similarity between two token sets."""
    if not a or not b:
        return 0.0
    intersection = a & b
    union = a | b
    return len(intersection) / len(union)


def _substring_match(shorter: str, longer: str) -> bool:
    """Check if the shorter normalized title is a substring of the longer one."""
    return shorter in longer and len(shorter) > 5


def find_similar_titles(
    new_title: str,
    existing_titles: Iterable[str],
    *,
    threshold: float = 0.5,
    max_results: int = 5,
) -> list[dict]:
    """Find titles similar to new_title from the existing_titles iterable.

    Returns a list of dicts with keys:
    - title: the similar title
    - similarity: float 0.0-1.0 (Jaccard token overlap)
    - reason: why it matched ("exact", "substring", "fuzzy")

    Args:
        new_title: The title to check for duplicates
        existing_titles: Iterable of existing titles to compare against
        threshold: Minimum similarity score to report (default 0.5)
        max_results: Maximum number of matches to return (default 5)

    Returns:
        List of dicts describing each match, sorted by similarity descending
    """
    new_normalized = _normalize(new_title)
    new_tokens = _tokens(new_title)

    if not new_normalized:
        return []

    matches = []

    for existing in existing_titles:
        existing_normalized = _normalize(existing)
        if not existing_normalized:
            continue

        # Exact match (after normalization)
        if new_normalized == existing_normalized:
            matches.append(
                {
                    "title": existing,
                    "similarity": 1.0,
                    "reason": "exact",
                }
            )
            continue

        # Substring containment (one title contains the other)
        shorter = min(new_normalized, existing_normalized, key=len)
        longer = max(new_normalized, existing_normalized, key=len)
        if _substring_match(shorter, longer):
            matches.append(
                {
                    "title": existing,
                    "similarity": 0.9,
                    "reason": "substring",
                }
            )
            continue

        # Fuzzy token overlap
        existing_tokens = _tokens(existing)
        similarity = _jaccard_similarity(new_tokens, existing_tokens)

        if similarity >= threshold:
            matches.append(
                {
                    "title": existing,
                    "similarity": round(similarity, 3),
                    "reason": "fuzzy",
                }
            )

    # Sort by similarity descending, then by title for stability
    matches.sort(key=lambda m: (-m["similarity"], m["title"]))
    return matches[:max_results]


def _normalize_tokens(text: str) -> set[str]:
    """Extract significant tokens from text, lowercased, stopwords removed."""
    if not isinstance(text, str):
        return set()
    normalized = _normalize(text)
    stopwords = {
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "that",
        "this",
        "will",
        "are",
        "not",
        "but",
        "all",
        "any",
        "out",
        "scope",
        "add",
        "update",
        "fix",
        "implement",
        "create",
    }
    return {
        token
        for token in re.findall(r"[a-z0-9]+", normalized)
        if len(token) >= 3 and token not in stopwords
    }


def _story_text(item: dict) -> str:
    """Combine title and description for comparison."""
    title = item.get("title") or ""
    description = item.get("description") or ""
    return f"{title} {description}"


def detect_backlog_duplicates(
    backlog: list[dict],
    threshold: float = 0.65,
    min_shared: int = 2,
) -> list[dict]:
    """Detect pairs of active stories with similar titles/descriptions.

    Returns list of duplicate pairs:
    [
        {
            "story_a": {"identifier": "COM-123", "title": "...", "state": "..."},
            "story_b": {"identifier": "COM-456", "title": "...", "state": "..."},
            "similarity": 0.85,
            "shared_tokens": ["token1", "token2", ...],
        },
        ...
    ]
    """
    # Filter to active stories (not Done, not cancelled)
    active_states = {"Backlog", "Todo", "In Progress", "In Review"}
    active_stories = [
        item
        for item in backlog
        if isinstance(item, dict)
        and item.get("identifier")
        and item.get("title")
        and (item.get("state") or "") in active_states
    ]

    if len(active_stories) < 2:
        return []

    # Pre-compute tokens for each story
    story_tokens = []
    for story in active_stories:
        tokens = _normalize_tokens(_story_text(story))
        story_tokens.append((story, tokens))

    # Compare all pairs
    duplicates = []
    for i in range(len(story_tokens)):
        story_a, tokens_a = story_tokens[i]
        if len(tokens_a) < min_shared:
            continue

        for j in range(i + 1, len(story_tokens)):
            story_b, tokens_b = story_tokens[j]
            if len(tokens_b) < min_shared:
                continue

            shared = tokens_a & tokens_b
            if len(shared) < min_shared:
                continue

            # Use token overlap for similarity score
            similarity = len(shared) / min(len(tokens_a), len(tokens_b))
            if similarity < threshold:
                continue

            duplicates.append(
                {
                    "story_a": {
                        "identifier": story_a.get("identifier"),
                        "title": story_a.get("title"),
                        "state": story_a.get("state") or "",
                        "priority": story_a.get("priority"),
                    },
                    "story_b": {
                        "identifier": story_b.get("identifier"),
                        "title": story_b.get("title"),
                        "state": story_b.get("state") or "",
                        "priority": story_b.get("priority"),
                    },
                    "similarity": round(similarity, 3),
                    "shared_tokens": sorted(shared),
                }
            )

    # Sort by similarity descending
    duplicates.sort(key=lambda d: (-d["similarity"], d["story_a"]["identifier"]))
    return duplicates


def cluster_duplicates(pairs: list[dict]) -> list[list[dict]]:
    """Group duplicate pairs into clusters of related stories.

    Returns list of clusters, each cluster is a list of story dicts.
    """
    if not pairs:
        return []

    # Build adjacency graph
    from collections import defaultdict

    graph = defaultdict(set)
    stories = {}
    for pair in pairs:
        id_a = pair["story_a"]["identifier"]
        id_b = pair["story_b"]["identifier"]
        graph[id_a].add(id_b)
        graph[id_b].add(id_a)
        stories[id_a] = pair["story_a"]
        stories[id_b] = pair["story_b"]

    # Find connected components (clusters)
    visited = set()
    clusters = []

    for story_id in graph:
        if story_id in visited:
            continue

        # BFS to find all connected stories
        cluster = []
        queue = [story_id]
        while queue:
            current = queue.pop(0)
            if current in visited:
                continue
            visited.add(current)
            cluster.append(stories[current])
            for neighbor in graph[current]:
                if neighbor not in visited:
                    queue.append(neighbor)

        if len(cluster) >= 2:
            clusters.append(cluster)

    # Sort clusters by size descending
    clusters.sort(key=lambda c: (-len(c), c[0]["identifier"]))
    return clusters


async def run_duplicate_scan(
    threshold: float = 0.65,
) -> dict:
    """Load backlog and scan for duplicate stories.

    Returns:
        {
            "pairs": [...],  # list of duplicate pairs
            "clusters": [...],  # grouped clusters
            "total_active": N,
            "total_duplicates": M,
            "error": str | None,
        }
    """
    try:
        from issue_client import get_backlog

        backlog = await get_backlog()

        # Count active stories
        active_states = {"Backlog", "Todo", "In Progress", "In Review"}
        active_count = sum(
            1
            for item in backlog
            if isinstance(item, dict) and (item.get("state") or "") in active_states
        )

        pairs = detect_backlog_duplicates(backlog, threshold=threshold)
        clusters = cluster_duplicates(pairs)

        return {
            "pairs": pairs,
            "clusters": clusters,
            "total_active": active_count,
            "total_duplicates": len(pairs),
            "error": None,
        }
    except Exception as exc:
        import logging

        logging.getLogger(__name__).error("duplicate scan failed", exc_info=True)
        return {
            "pairs": [],
            "clusters": [],
            "total_active": 0,
            "total_duplicates": 0,
            "error": str(exc),
        }
