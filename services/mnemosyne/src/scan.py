"""Story-scanning helpers: the ScanResult model and the profile:* skip predicate."""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel


class ScanResult(BaseModel):
    scanned: int = 0
    skipped: int = 0
    updated: int = 0


def should_skip(issue: Mapping[str, Any]) -> bool:
    """Return True when the issue carries a ``profile:*`` label, else False.

    Fail-soft: a missing or non-list ``labels`` value is treated as no match.
    """
    labels = issue.get("labels")
    if not isinstance(labels, (list, tuple)):
        return False
    return any(
        isinstance(label, str) and label.startswith("profile:") for label in labels
    )
