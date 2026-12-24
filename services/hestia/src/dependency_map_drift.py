"""Detect drift between cross-epic dependency records, wiki article, and current epics."""

import logging
import re

from athena_client import UpstreamError
from clio_client import get_item, query_items
from cross_epic_dependencies import APP_PARTITION as DEPENDENCY_PARTITION
from cross_epic_dependencies import _normalize_record
from issue_client import get_backlog

logger = logging.getLogger(__name__)

WIKI_ARTICLE_ID = "cross-epic-dependency-map"


def _extract_epic_ids(backlog: list[dict]) -> set[str]:
    """Return the set of epic identifiers (stories that are parents of other stories)."""
    parent_ids = {item.get("parent") for item in backlog if item.get("parent")}
    return {
        item.get("identifier")
        for item in backlog
        if item.get("identifier") and item.get("identifier") in parent_ids
    }


def _extract_story_ids(backlog: list[dict]) -> set[str]:
    """Return the set of all story identifiers in the backlog."""
    ids: set[str] = set()
    for item in backlog:
        identifier = item.get("identifier")
        if isinstance(identifier, str) and identifier:
            ids.add(identifier)
    return ids


def _parse_wiki_article(content: str) -> list[dict]:
    """Parse the wiki article markdown table into shared dependency entries.

    Returns list of {name, consumer_ids} dicts.
    """
    entries = []
    for line in content.splitlines():
        if not line.startswith("|"):
            continue
        cells = line.split("|")
        if len(cells) < 4:
            continue
        name_cell = cells[1].strip()
        consumers_cell = cells[2].strip()
        consumer_ids = re.findall(r"COM-\d+", consumers_cell)
        if not name_cell or not consumer_ids:
            continue
        if re.fullmatch(r":?-+:?", name_cell):
            continue
        name_match = re.search(r"\*\*(.+?)\*\*", name_cell)
        if name_match:
            name = name_match.group(1).strip()
        else:
            name = name_cell.replace("*", "").strip()
            name = re.split(r"\s+for\s+|\s+—\s+", name, maxsplit=1)[0].strip()
        if name:
            entries.append({"name": name, "consumer_ids": consumer_ids})
    return entries


def detect_dependency_map_drift(
    records: list[dict],
    backlog: list[dict],
    wiki_content: str | None,
) -> dict:
    """Detect drift between dependency records, wiki article, and current epics.

    Returns:
        {
            "stale_records": [...],  # records referencing non-existent epics
            "stale_wiki_entries": [...],  # wiki entries referencing non-existent stories
            "missing_records": [...],  # wiki entries not in records
            "error": str | None,
        }
    """
    epic_ids = _extract_epic_ids(backlog)
    story_ids = _extract_story_ids(backlog)

    # Check records for stale epic references
    stale_records = []
    for record in records:
        if not isinstance(record, dict):
            continue
        source = record.get("source_epic", "")
        target = record.get("target_epic", "")
        if source and source not in epic_ids:
            stale_records.append(
                {
                    "id": record.get("id"),
                    "field": "source_epic",
                    "value": source,
                    "reason": "epic no longer exists",
                }
            )
        if target and target not in epic_ids:
            stale_records.append(
                {
                    "id": record.get("id"),
                    "field": "target_epic",
                    "value": target,
                    "reason": "epic no longer exists",
                }
            )

    # Check wiki article for stale story references
    stale_wiki_entries = []
    wiki_entries = []
    if wiki_content:
        wiki_entries = _parse_wiki_article(wiki_content)
        for entry in wiki_entries:
            for consumer_id in entry["consumer_ids"]:
                if consumer_id not in story_ids:
                    stale_wiki_entries.append(
                        {
                            "name": entry["name"],
                            "consumer_id": consumer_id,
                            "reason": "story no longer exists",
                        }
                    )

    # Check for wiki entries not reflected in records
    # (wiki has shared dependencies that aren't in the CRUD records)
    record_pairs = {
        (r.get("source_epic"), r.get("target_epic"))
        for r in records
        if isinstance(r, dict)
    }
    missing_records = []
    for entry in wiki_entries:
        # Wiki entries reference stories, not epics directly, so we can't do a direct comparison
        # Instead, flag if wiki has entries but no records exist at all
        pass
    if wiki_entries and not records:
        missing_records.append(
            {
                "reason": "wiki article has entries but no dependency records exist",
                "wiki_entry_count": len(wiki_entries),
            }
        )

    return {
        "stale_records": stale_records,
        "stale_wiki_entries": stale_wiki_entries,
        "missing_records": missing_records,
        "error": None,
    }


async def run_dependency_map_drift_check() -> dict:
    """Load dependency records, backlog, and wiki article; return drift findings."""
    try:
        # Load cross-epic dependency records
        raw_records = await query_items(DEPENDENCY_PARTITION, strict=True)
        records = [r for item in raw_records if (r := _normalize_record(item))]

        # Load current backlog
        backlog = await get_backlog()

        # Load wiki article
        wiki_content = None
        try:
            article = await get_item("wiki", WIKI_ARTICLE_ID)
            if article:
                wiki_content = article.get("content", "")
        except Exception as exc:
            logger.warning("failed to load wiki article %s: %s", WIKI_ARTICLE_ID, exc)

        findings = detect_dependency_map_drift(records, backlog, wiki_content)
        return {
            "total_records": len(records),
            "total_wiki_entries": len(_parse_wiki_article(wiki_content or "")),
            "stale_records": findings["stale_records"],
            "stale_wiki_entries": findings["stale_wiki_entries"],
            "missing_records": findings["missing_records"],
            "error": None,
        }
    except Exception as exc:
        logger.error("dependency map drift check failed", exc_info=True)
        return {
            "total_records": 0,
            "total_wiki_entries": 0,
            "stale_records": [],
            "stale_wiki_entries": [],
            "missing_records": [],
            "error": str(exc),
        }
