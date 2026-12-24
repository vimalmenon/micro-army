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
