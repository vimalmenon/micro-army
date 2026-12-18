"""Story-structure backfill CLI skeleton for Clio KV.

Dry-run is the default. Follow-up stories will wire the backfill build_*
helpers and write paths into this module.
"""

import argparse
from collections.abc import Sequence

STORY_APP = "story"
PLACEHOLDER = "Acceptance criteria to be defined."
DRY_RUN_BANNER = "DRY RUN — no changes written"


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for the backfill."""
    parser = argparse.ArgumentParser(description="Backfill story structure in Clio KV.")
    parser.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Write changes to Clio KV (default: dry-run).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the story-structure backfill CLI (dry-run unless --apply is passed)."""
    args = build_parser().parse_args(argv)
    if not args.apply:
        print(DRY_RUN_BANNER)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
