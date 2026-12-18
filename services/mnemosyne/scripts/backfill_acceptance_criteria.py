"""CLI backfill for acceptance-criteria placeholders on main stories.

Default mode is a read-only dry-run that counts main stories missing
acceptance criteria; pass --apply to write acceptance-criteria placeholders
through the apply module's Clio KV put_item path.
"""

import argparse
import asyncio
import logging
from typing import Any, Sequence

import apply
import models

logger = logging.getLogger(__name__)

DRY_RUN_LINE = "Dry run — no changes written"


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser; dry-run is the default and --apply enables writes."""
    parser = argparse.ArgumentParser(
        description="Backfill acceptance criteria placeholders (default: dry-run)"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write acceptance-criteria placeholders (default: dry-run)",
    )
    return parser


async def run_backfill(
    *, apply_writes: bool = False, stories: list[dict[str, Any]] | None = None
) -> dict[str, int]:
    """Count main stories missing acceptance criteria; write only with apply_writes."""
    items = list(stories) if stories is not None else await apply.query_items()
    missing = models.find_main_stories_missing_acceptance_criteria(items)
    result = {"missing": len(missing), "writes": 0}
    line = f"Main stories missing acceptance criteria: {len(missing)}"
    print(line)
    logger.info(line)
    if not apply_writes:
        print(DRY_RUN_LINE)
        logger.info(DRY_RUN_LINE)
        return result
    result["writes"] = await apply.apply_story_structure(items)
    written = f"Wrote {result['writes']} item(s)"
    print(written)
    logger.info(written)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI args and run the backfill (dry-run unless --apply is passed)."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_backfill(apply_writes=args.apply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
