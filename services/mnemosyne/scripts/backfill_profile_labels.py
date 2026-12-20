"""Backfill ``profile:<name>`` labels onto issues that have no profile label.

Dry-run by default (counts only); pass ``--apply`` to add the label through the
Mnemosyne HTTP API. Idempotent: an issue that already carries any ``profile:*``
label is left untouched, so a second run reports zero writes.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import urllib.parse
from typing import Any, Sequence

import httpx

from shared.profiles import (
    DEFAULT_STORY_PROFILE,
    PROFILE_LABEL_PREFIX,
    profile_label,
    profile_labels,
)

logger = logging.getLogger(__name__)

PAGE_SIZE = 250
DRY_RUN_LINE = "Dry run — no changes written"


def base_url() -> str:
    return os.environ.get("MNEMOSYNE_BASE_URL", "http://mnemosyne:8000").rstrip("/")


def headers() -> dict[str, str]:
    return {
        "X-API-Key": os.environ.get("MNEMOSYNE_API_KEY", ""),
        "Content-Type": "application/json",
    }


async def list_issues(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Every issue in the store, page by page."""
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        resp = await client.get(
            f"{base_url()}/api/v1/issues",
            params={"limit": PAGE_SIZE, "offset": offset},
            headers=headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        page = data.get("items") or []
        items.extend(page)
        if not page or not data.get("next_cursor"):
            return items
        offset += len(page)


def issues_missing_profile(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Issues that carry no ``profile:*`` label at all."""
    return [item for item in items if not profile_labels(item.get("labels") or [])]


def classify_issue(issue: dict[str, Any]) -> str:
    """Classify an issue for profile-label backfill.

    Returns ``"skip"`` when the issue already carries any label beginning with
    ``profile:``; otherwise returns ``"update"`` because it needs
    ``profile:admin``. Pure: performs no I/O and does not mutate ``issue``.
    """
    labels = issue.get("labels") if isinstance(issue, dict) else None
    if isinstance(labels, (list, tuple)):
        for label in labels:
            if isinstance(label, str) and label.startswith(PROFILE_LABEL_PREFIX):
                return "skip"
    return "update"


async def run_backfill(
    *,
    apply_writes: bool = False,
    client: httpx.AsyncClient | None = None,
    profile: str = DEFAULT_STORY_PROFILE,
) -> dict[str, int]:
    """Report (and optionally write) profile labels; returns the counts."""
    label = profile_label(profile)
    result = {"total": 0, "missing": 0, "writes": 0}
    if client is None:
        async with httpx.AsyncClient(timeout=30.0) as owned:
            return await run_backfill(
                apply_writes=apply_writes, client=owned, profile=profile
            )

    items = await list_issues(client)
    missing = issues_missing_profile(items)
    result["total"] = len(items)
    result["missing"] = len(missing)
    print(f"Issues without a profile label: {len(missing)} of {len(items)}")
    logger.info("issues without a profile label: %d of %d", len(missing), len(items))
    if not apply_writes:
        print(DRY_RUN_LINE)
        logger.info(DRY_RUN_LINE)
        return result

    for item in missing:
        identifier = item["identifier"]
        resp = await client.post(
            f"{base_url()}/api/v1/issues/{urllib.parse.quote(identifier, safe='')}/labels",
            json={"label": label},
            headers=headers(),
        )
        resp.raise_for_status()
        result["writes"] += 1
    print(f"Added {label} to {result['writes']} issue(s)")
    logger.info("added %s to %d issue(s)", label, result["writes"])
    return result


class _ProfileBackfillArgumentParser(argparse.ArgumentParser):
    """Parser that exposes an explicit dry-run default for the backfill mode."""

    def parse_args(self, args: Sequence[str] | None = None, namespace: Any = None):
        parsed = super().parse_args(args, namespace)
        if not parsed.dry_run and not parsed.apply:
            parsed.dry_run = True
        elif parsed.apply:
            parsed.dry_run = False
        return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = _ProfileBackfillArgumentParser(
        description="Backfill profile labels on issues (default: dry-run)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="preview changes without writing (default)",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="write the profile label (default: dry-run)",
    )
    parser.add_argument(
        "--profile",
        default=DEFAULT_STORY_PROFILE,
        help=f"profile name to backfill (default: {DEFAULT_STORY_PROFILE})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    apply_writes = bool(args.apply) and not bool(args.dry_run)
    asyncio.run(run_backfill(apply_writes=apply_writes, profile=args.profile))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
