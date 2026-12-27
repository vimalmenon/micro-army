"""Simple in-memory rate limiter for UX reviews (COM-5).

Limits reviews to 10 per hour per story using a sliding window of timestamps.
"""

from __future__ import annotations

import time
from collections import defaultdict

# Max reviews per story per hour
MAX_REVIEWS_PER_HOUR = 10
WINDOW_SECONDS = 3600  # 1 hour

# story_id -> list of timestamps (monotonic seconds)
_request_log: dict[str, list[float]] = defaultdict(list)


def check_rate_limit(story_id: str) -> bool:
    """Return True if the request is allowed, False if rate-limited.

    Side effect: records the current timestamp if allowed.
    """
    now = time.monotonic()
    cutoff = now - WINDOW_SECONDS

    # Prune old entries
    timestamps = _request_log[story_id]
    _request_log[story_id] = [t for t in timestamps if t > cutoff]

    if len(_request_log[story_id]) >= MAX_REVIEWS_PER_HOUR:
        return False

    _request_log[story_id].append(now)
    return True


def reset_rate_limit(story_id: str | None = None) -> None:
    """Reset rate limit state. For testing only."""
    if story_id is None:
        _request_log.clear()
    else:
        _request_log.pop(story_id, None)
