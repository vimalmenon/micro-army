"""Read-only scope-profile allocation quota calculations."""

from datetime import datetime, timedelta, timezone

from scope_profiles import ALLOCATION_NAMES
from story_attribution import profile_from_labels
from story_states import OPEN_STATES, normalize_state

QUOTA_WINDOW_DAYS = 30
QUOTA_TOLERANCE_PCT = 10


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def compute_quota(
    backlog: list[dict],
    allocations: dict,
    now: datetime | None = None,
    window_days: int = QUOTA_WINDOW_DAYS,
    tolerance_pct: int = QUOTA_TOLERANCE_PCT,
) -> dict:
    """Compute actual and target allocation shares for recent open stories."""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    else:
        current_time = current_time.astimezone(timezone.utc)
    cutoff = current_time - timedelta(days=window_days)
    parent_ids = {story.get("parent") for story in backlog if story.get("parent")}
    counts = {name: 0 for name in ALLOCATION_NAMES}
    neutral_count = 0

    for story in backlog:
        identifier = story.get("identifier")
        created_at = _parse_timestamp(story.get("created_at"))
        if (
            identifier is None
            or identifier in parent_ids
            or normalize_state(story.get("state")) not in OPEN_STATES
            or created_at is None
            or created_at < cutoff
        ):
            continue
        # Only an explicit canonical profile:<name> label counts toward a
        # profile's share; untagged/neutral stories never enter the denominator.
        profile = profile_from_labels(story.get("labels"))
        if profile in counts:
            counts[profile] += 1
        else:
            neutral_count += 1

    total_stories = sum(counts.values()) + neutral_count
    profile_total = sum(counts.values())
    profiles = []
    for name in ALLOCATION_NAMES:
        actual_count = counts[name]
        actual_pct = (
            round(actual_count * 100 / profile_total, 1) if profile_total else 0.0
        )
        target_pct = int(allocations.get(name, 0))
        delta_pct = round(actual_pct - target_pct, 1)
        profiles.append(
            {
                "name": name,
                "target_pct": target_pct,
                "actual_pct": actual_pct,
                "actual_count": actual_count,
                "delta_pct": delta_pct,
                "on_target": abs(actual_pct - target_pct) <= tolerance_pct,
                "within_tolerance": abs(delta_pct) <= tolerance_pct,
            }
        )

    neutral_pct = (
        round(neutral_count * 100 / total_stories, 1) if total_stories else 0.0
    )
    return {
        "window_days": window_days,
        "tolerance_pct": tolerance_pct,
        "total_stories": total_stories,
        "profile_total": profile_total,
        "profiles": profiles,
        "neutral_count": neutral_count,
        "neutral_pct": neutral_pct,
        "untagged_count": neutral_count,
        "untagged_pct": neutral_pct,
    }
