#!/usr/bin/env python3
"""Seed the QA wiki namespace (COM-54).

Creates the three QA-owned wiki articles in Clio app="wiki" if missing:

- qa-standards
- qa-business-logic
- qa-gap-register

Usage:
    cd services/hestia && PYTHONPATH=src:../.. python3 scripts/seed_qa_wiki.py
    ... python3 scripts/seed_qa_wiki.py --overwrite
    ... python3 scripts/seed_qa_wiki.py --sync-stores
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from qa_wiki import (
    seed_qa_wiki_articles,
    sync_qa_business_logic_article,
    sync_qa_gap_register_article,
)


async def _run(overwrite: bool, sync_stores: bool) -> dict:
    result = await seed_qa_wiki_articles(overwrite=overwrite)
    if sync_stores:
        await sync_qa_business_logic_article()
        await sync_qa_gap_register_article()
        result["synced"] = ["qa-business-logic", "qa-gap-register"]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed QA wiki namespace articles")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing QA wiki articles instead of skipping them",
    )
    parser.add_argument(
        "--sync-stores",
        action="store_true",
        help="Also render structured QA stores into their wiki articles",
    )
    args = parser.parse_args(argv)
    result = asyncio.run(_run(args.overwrite, args.sync_stores))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if not result.get("errors") else 1


if __name__ == "__main__":
    sys.exit(main())
