"""Read-only scope-profile allocation quota calculations."""

import random
from datetime import datetime, timedelta, timezone

from scope_profiles import ALLOCATION_NAMES
from story_attribution import profile_from_labels
from story_states import OPEN_STATES, normalize_state

from shared.profiles import profile_label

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


def choose_creation_profile(
    quota: dict,
    allocations: dict,
    rng: random.Random | None = None,
) -> dict:
    """Choose the profile for the next created story from the quota window.

    The profile furthest below its target (outside the tolerance band) gets
    the next unit of created work.  When every profile is within tolerance
    (or only over-target profiles remain), creation follows the stored
    allocation weights; profiles over target beyond tolerance stay in the
    pool with a de-prioritised weight rather than being blocked.
    """
    profiles = [
        profile
        for profile in quota.get("profiles", [])
        if isinstance(profile, dict) and profile.get("name") in ALLOCATION_NAMES
    ]
    if not profiles:
        name = ALLOCATION_NAMES[0]
        return {
            "profile": name,
            "reason": "no quota data available; default profile",
            "source": "fallback",
            "deficit_pct": None,
            "actual_pct": None,
            "target_pct": int(allocations.get(name, 0)),
            "tolerance_pct": int(quota.get("tolerance_pct", QUOTA_TOLERANCE_PCT)),
            "window_days": int(quota.get("window_days", QUOTA_WINDOW_DAYS)),
            "satisfied": True,
            "de_prioritised": False,
        }

    tolerance = float(quota.get("tolerance_pct", QUOTA_TOLERANCE_PCT))
    profiles = [
        {
            **profile,
            "_deficit": float(profile.get("target_pct", 0))
            - float(profile.get("actual_pct", 0)),
        }
        for profile in profiles
    ]

    under = [profile for profile in profiles if profile["_deficit"] > tolerance]
    if under:
        winner = max(
            under,
            key=lambda profile: (
                profile["_deficit"],
                int(allocations.get(profile["name"], 0)),
                -ALLOCATION_NAMES.index(profile["name"]),
            ),
        )
        gap = winner["_deficit"]
        chosen = {
            "profile": winner["name"],
            "reason": (
                f"quota deficit: {winner['name']} is furthest below target "
                f"({winner.get('actual_pct', 0)}% actual vs "
                f"{winner.get('target_pct', 0)}% target, {gap:.1f}pp below; "
                f"outside +/-{tolerance:g}pp tolerance)"
            ),
            "source": "quota_deficit",
            "deficit_pct": round(gap, 1),
            "actual_pct": winner.get("actual_pct"),
            "target_pct": winner.get("target_pct"),
            "tolerance_pct": tolerance,
            "window_days": int(quota.get("window_days", QUOTA_WINDOW_DAYS)),
            "satisfied": False,
            "de_prioritised": False,
            "allocations": dict(allocations),
            "quota_profiles": [_public_quota_profile(p) for p in profiles],
        }
        return chosen

    weighted_pool = []
    weights = []
    for profile in profiles:
        allocation_weight = int(allocations.get(profile["name"], 0))
        over_target = -profile["_deficit"] > tolerance
        # Over-target profiles stay selectable (not blocked) with a low weight;
        # satisfied/within-tolerance profiles follow the stored allocations.
        weight = 1 if over_target else max(allocation_weight, 1)
        weighted_pool.append((profile, over_target))
        weights.append(weight)

    chooser = rng or random
    profile, over_target = chooser.choices(weighted_pool, weights=weights, k=1)[0]
    names_over: list[str] = [p["name"] for p, is_over in weighted_pool if is_over]
    if names_over:
        de_prioritised_note = (
            "over-target profile(s) de-prioritised (not blocked): "
            + ", ".join(names_over)
        )
    else:
        de_prioritised_note = f"all profiles within +/-{tolerance:g}pp tolerance"
    chosen = {
        "profile": profile["name"],
        "reason": (
            f"quota weighted fallback: {de_prioritised_note}; "
            "weighted by stored allocation percentages"
        ),
        "source": "allocation_weights",
        "deficit_pct": round(profile["_deficit"], 1),
        "actual_pct": profile.get("actual_pct"),
        "target_pct": profile.get("target_pct"),
        "tolerance_pct": tolerance,
        "window_days": int(quota.get("window_days", QUOTA_WINDOW_DAYS)),
        "satisfied": True,
        "de_prioritised": bool(over_target),
        "allocations": dict(allocations),
        "quota_profiles": [_public_quota_profile(p) for p in profiles],
    }
    return chosen


def _public_quota_profile(profile: dict) -> dict:
    return {key: value for key, value in profile.items() if key != "_deficit"}


def select_creation_profile(
    backlog: list[dict],
    allocations: dict,
    *,
    now: datetime | None = None,
    window_days: int = QUOTA_WINDOW_DAYS,
    tolerance_pct: int = QUOTA_TOLERANCE_PCT,
    rng: random.Random | None = None,
    extra_profiles: list[str] | None = None,
) -> dict:
    """Compute the 30-day quota and choose the next creation profile."""
    extra_stories = []
    current = now or datetime.now(timezone.utc)
    stamp = current.isoformat()
    for index, profile in enumerate(extra_profiles or []):
        if profile not in ALLOCATION_NAMES:
            continue
        extra_stories.append(
            {
                "identifier": f"__creation_pending_{index}__",
                "title": "pending creation",
                "labels": [profile_label(profile)],
                "state": "Todo",
                "created_at": stamp,
            }
        )
    window = compute_quota(
        [*backlog, *extra_stories],
        allocations,
        now=current,
        window_days=window_days,
        tolerance_pct=tolerance_pct,
    )
    choice = choose_creation_profile(window, allocations, rng=rng)
    choice["quota"] = window
    return choice
