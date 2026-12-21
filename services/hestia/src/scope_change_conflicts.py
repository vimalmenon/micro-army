"""Duplicate and conflict detection for Oracle scope change request intake."""

import re

import scope_validation
from story_states import IN_FLIGHT_STATES, normalize_state

OPEN_REQUEST_STATUSES = frozenset({"draft", "submitted", "under review", "pending"})
_STOPWORDS = frozenset(
    {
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
    }
)
_SIMILARITY_THRESHOLD = 0.75


def _normalize_entries(entries) -> set[str]:
    if not isinstance(entries, list):
        return set()
    return {
        entry.strip().casefold()
        for entry in entries
        if isinstance(entry, str) and entry.strip()
    }


def _normalize_text(text) -> str:
    if not isinstance(text, str):
        return ""
    return " ".join(text.split()).casefold()


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.casefold())
        if len(token) >= 3 and token not in _STOPWORDS
    }


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def detect_scope_change_conflicts(
    proposed_scope_text: str,
    proposed_in_scope: list[str],
    proposed_out_of_scope: list[str],
    current_scope: dict,
    open_requests: list[dict],
    backlog: list[dict],
) -> dict:
    """Compare a new scope request with open requests and active stories."""
    new_in = _normalize_entries(proposed_in_scope)
    new_out = _normalize_entries(proposed_out_of_scope)
    new_entries = new_in | new_out
    new_text = _normalize_text(proposed_scope_text)
    new_tokens = _tokens(new_text)
    duplicates: list[dict] = []
    conflicts: list[dict] = []

    for request in open_requests:
        if not isinstance(request, dict):
            continue
        status = str(request.get("status") or "")
        if status.strip().casefold() not in OPEN_REQUEST_STATUSES:
            continue
        request_id = request.get("id") or request.get("identifier") or ""
        if not isinstance(request_id, str) or not request_id:
            continue

        other_in = _normalize_entries(request.get("proposed_in_scope"))
        other_out = _normalize_entries(request.get("proposed_out_of_scope"))
        other_entries = other_in | other_out
        other_text = _normalize_text(request.get("proposed_scope_text"))
        other_tokens = _tokens(other_text)

        same_lists = bool(new_entries or other_entries) and (
            new_in == other_in and new_out == other_out
        )
        same_text = bool(new_text) and new_text == other_text
        entry_similarity = (
            _jaccard(new_in, other_in) + _jaccard(new_out, other_out)
        ) / 2
        text_similarity = _jaccard(new_tokens, other_tokens)
        reasons: list[str] = []
        if same_lists:
            reasons.append("identical_scope_lists")
        if same_text:
            reasons.append("identical_scope_text")
        if (
            not same_lists
            and entry_similarity >= _SIMILARITY_THRESHOLD
            and len(new_entries & other_entries) >= 2
        ):
            reasons.append("overlapping_scope_entries")
        if (
            not same_text
            and text_similarity >= 0.8
            and len(new_tokens) >= 3
            and len(other_tokens) >= 3
        ):
            reasons.append("similar_scope_text")

        if reasons:
            similarity = (
                1.0
                if same_lists or same_text
                else round(max(entry_similarity, text_similarity), 2)
            )
            duplicates.append(
                {
                    "request_id": request_id,
                    "status": status,
                    "similarity": similarity,
                    "reasons": reasons,
                    "shared_in_scope": sorted(new_in & other_in),
                    "shared_out_of_scope": sorted(new_out & other_out),
                }
            )

        for entry in sorted(new_in & other_out):
            conflicts.append(
                {
                    "kind": "open_request_conflict",
                    "request_id": request_id,
                    "entry": entry,
                    "field": "proposed_in_scope",
                    "other_field": "proposed_out_of_scope",
                    "feature": None,
                    "story_ids": [],
                    "message": (
                        f"Open request {request_id} marks '{entry}' out of scope, "
                        "but this request adds it in scope."
                    ),
                }
            )
        for entry in sorted(new_out & other_in):
            conflicts.append(
                {
                    "kind": "open_request_conflict",
                    "request_id": request_id,
                    "entry": entry,
                    "field": "proposed_out_of_scope",
                    "other_field": "proposed_in_scope",
                    "feature": None,
                    "story_ids": [],
                    "message": (
                        f"Open request {request_id} adds '{entry}' in scope, "
                        "but this request marks it out of scope."
                    ),
                }
            )

    active_stories: list[tuple[str, dict]] = []
    for story in backlog or []:
        if not isinstance(story, dict):
            continue
        identifier = story.get("identifier")
        if not isinstance(identifier, str) or not identifier:
            continue
        if normalize_state(story.get("state")) in IN_FLIGHT_STATES:
            active_stories.append((identifier, story))
    current_in = (
        current_scope.get("in_scope")
        if isinstance(current_scope, dict)
        and isinstance(current_scope.get("in_scope"), list)
        else []
    )
    current_out = _normalize_entries(
        current_scope.get("out_of_scope")
        if isinstance(current_scope, dict)
        and isinstance(current_scope.get("out_of_scope"), list)
        else []
    )
    removed = scope_validation.compute_removed_features(
        current_in, proposed_in_scope, proposed_out_of_scope
    )
    checked_features: set[str] = set()
    new_out_scope = [
        entry
        for entry in proposed_out_of_scope
        if isinstance(entry, str) and _normalize_text(entry) not in current_out
    ]
    for feature in [*removed, *new_out_scope]:
        normalized_feature = _normalize_text(feature)
        if not normalized_feature or normalized_feature in checked_features:
            continue
        checked_features.add(normalized_feature)
        story_ids = [
            identifier
            for identifier, story in active_stories
            if scope_validation._story_matches_feature(story, feature)
        ]
        if not story_ids:
            continue
        conflicts.append(
            {
                "kind": "active_story_conflict",
                "request_id": None,
                "entry": None,
                "field": "proposed_in_scope",
                "other_field": None,
                "feature": feature,
                "story_ids": story_ids,
                "message": (
                    f"Changing scope for '{feature}' conflicts with "
                    f"{len(story_ids)} active "
                    f"{'story' if len(story_ids) == 1 else 'stories'}: "
                    f"{', '.join(story_ids)}."
                ),
            }
        )

    return {"duplicate_candidates": duplicates, "conflicts": conflicts}
