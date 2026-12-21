"""Audit Mnemosyne story structure and backfill parents and Clio PO specs."""

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HESTIA_PATH = Path(__file__).resolve().parents[1]
REPO_ROOT = HESTIA_PATH.parents[1]
sys.path[:0] = [str(HESTIA_PATH / "src"), str(REPO_ROOT)]
if __name__ == "__main__":
    os.environ["ISSUE_STORE"] = "mnemosyne"

import mnemosyne_client
import po
from clio_client import get_item_strict, put_item, update_item_fields
from shared.profiles import DEFAULT_STORY_PROFILE, profile_label
from story_states import normalize_state
from story_structure import (
    PLACEHOLDER_ACCEPTANCE_CRITERIA,
    has_real_acceptance_criteria,
    is_placeholder_acceptance_criteria,
)

logger = logging.getLogger("backfill_story_structure")
OPEN_BACKFILL_STATES = frozenset({"Backlog", "Grooming", "In Progress", "Blocked"})
PLACEHOLDER_WRITE_STATES = OPEN_BACKFILL_STATES - {"Blocked"}
RETRO_DAILY_LABEL = "retro:daily"
PLACEHOLDER = PLACEHOLDER_ACCEPTANCE_CRITERIA
BUCKET_TITLE_PREFIX = "Story structure backfill bucket: "
BUCKET_DESCRIPTION = (
    "## Acceptance criteria\n"
    "- Groups legacy stories without an inferable epic/feature parent under a "
    "deterministic navigable bucket.\n"
)
ISSUE_REFERENCE = re.compile(r"\b[A-Z][A-Z0-9]*-\d+\b", re.IGNORECASE)
SPEC_APP = "po"
WIKI_PATH = REPO_ROOT / "wiki" / "story-structure.md"
SIGNOFF_FORBIDDEN = ("pending", "todo", "tbd", "required", "template", "awaiting")
AUDIT_HEADING = "## Backfill audit report"


class SignoffRequiredError(RuntimeError):
    """Apply was requested without recorded PO and Oracle approval."""


def check_signoff(path: Path | str | None = None) -> list[str]:
    """Return missing sign-off roles from the wiki and environment."""
    path = Path(path) if path is not None else WIKI_PATH
    wiki = path.read_text(encoding="utf-8") if path.is_file() else ""
    section = re.search(r"(?ims)^##[ \t]+sign-off[ \t]*$.*?(?=^##[ \t]|\Z)", wiki)
    env = re.sub(r"[;|]", "\n", os.getenv("BACKFILL_SIGNOFF", ""))
    text = (section.group() if section else wiki) + "\n" + env
    recorded = set()
    for role, value in re.findall(
        r"(?im)^[ \t]*[-*]?[ \t]*(PO|Oracle)[ \t]*"
        r"(?:sign[- ]?off)?[ \t]*[:=][ \t]*(.+)$",
        text,
    ):
        value = value.strip().lower()
        if value and not any(word in value for word in SIGNOFF_FORBIDDEN):
            recorded.add(role.lower())
    return [role for role in ("PO", "Oracle") if role.lower() not in recorded]


def ensure_signoff(path: Path | str | None = None) -> None:
    missing = check_signoff(path)
    if missing:
        raise SignoffRequiredError(
            "Apply mode requires recorded sign-off in the wiki or BACKFILL_SIGNOFF; "
            f"missing sign-off: {', '.join(missing)}"
        )


def update_audit_report(
    wiki_path: Path | str,
    *,
    before: dict,
    after: dict | None = None,
    timestamp: str | None = None,
) -> None:
    """Replace the audit table without changing the rest of the wiki."""
    path = Path(wiki_path)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""

    def cell(counts: dict[str, Any] | None, *keys: str) -> str:
        counts = counts or {}
        return next(
            (str(counts[key]) for key in keys if counts.get(key) is not None), "\u2014"
        )

    criteria_keys = ("missing_acceptance_criteria", "missing_criteria")
    lines = [AUDIT_HEADING, ""]
    if timestamp is not None:
        lines.extend([f"<!-- backfill-audit: {json.dumps({'at': timestamp})} -->", ""])
    lines.extend(
        [
            "| Metric | Before (dry-run) | After (apply) |",
            "| --- | --- | --- |",
            f"| Missing acceptance criteria | {cell(before, *criteria_keys)} | "
            f"{cell(after, *criteria_keys)} |",
            f"| Unparented stories | {cell(before, 'unparented')} | "
            f"{cell(after, 'unparented')} |",
        ]
    )
    section = "\n".join(lines) + "\n"
    existing = re.search(rf"(?ms)^{AUDIT_HEADING}[ \t]*$.*?(?=^##[ \t]|\Z)", text)
    if existing:
        suffix = text[existing.end() :]
        text = text[: existing.start()] + section + ("\n" + suffix if suffix else "")
    else:
        text = text.rstrip() + "\n\n" + section if text else section
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _identifier(item: dict) -> str:
    return str(item.get("identifier") or "").strip()


def _story_state(item: dict) -> str:
    return normalize_state(item.get("state") or item.get("status"))


def is_retro_daily_story(story: dict) -> bool:
    """Return whether a story is a daily retro record rather than work."""
    return any(
        str(label).strip().casefold() == RETRO_DAILY_LABEL.casefold()
        for label in story.get("labels") or []
    )


def is_epic_or_feature_candidate(item: dict, items: list[dict]) -> bool:
    identifier = _identifier(item)
    title = (item.get("title") or "").strip().casefold()
    return (
        any(
            label.strip().casefold() in {"epic", "feature", "main-story"}
            for label in item.get("labels") or []
        )
        or title.startswith(("epic:", "feature:", "epic ", "feature "))
        or (
            bool(identifier)
            and any(
                _identifier(child) != identifier
                and (child.get("parent") or child.get("parent_id") or "").strip()
                == identifier
                for child in items
            )
        )
    )


def epic_or_feature_candidates(items: list[dict]) -> dict[str, dict]:
    """Case-folded candidate index computed once (was O(n^2) per orphan)."""
    parents = {
        str(child.get("parent") or child.get("parent_id") or "").strip()
        for child in items
    }
    parents.discard("")
    out: dict[str, dict] = {}
    for item in items:
        candidate_id = _identifier(item)
        if not candidate_id:
            continue
        labels = {str(label).strip().casefold() for label in (item.get("labels") or [])}
        title = (item.get("title") or "").strip().casefold()
        if (
            labels & {"epic", "feature", "main-story"}
            or title.startswith(("epic:", "feature:", "epic ", "feature "))
            or candidate_id in parents
        ):
            out[candidate_id.casefold()] = item
    return out


def infer_parent_identifier(
    story: dict, candidates: dict[str, dict] | list[dict]
) -> str | None:
    identifier = _identifier(story).casefold()
    if isinstance(candidates, list):
        candidates = epic_or_feature_candidates(candidates)
    candidates = {
        candidate_id: item
        for candidate_id, item in candidates.items()
        if candidate_id != identifier
    }
    text = [story.get("title") or "", story.get("description") or ""]
    for source in [*(story.get("labels") or []), *text]:
        for reference in ISSUE_REFERENCE.finditer(source):
            if candidate := candidates.get(reference[0].casefold()):
                return _identifier(candidate)

    text = [source.casefold() for source in text]
    return min(
        (
            _identifier(item)
            for item in candidates.values()
            if len(title := (item.get("title") or "").strip().casefold()) >= 8
            and any(title in source for source in text)
        ),
        default=None,
    )


def bucket_key(story: dict) -> str:
    created = story.get("created_at") or story.get("createdAt")
    if isinstance(created, str):
        try:
            date = datetime.fromisoformat(created)
        except ValueError:
            pass
        else:
            return f"{date.year}-Q{(date.month - 1) // 3 + 1}"
    return "undated"


def bucket_title(key: str) -> str:
    return BUCKET_TITLE_PREFIX + key


async def run_backfill(
    *,
    apply: bool = False,
    update_wiki: bool = False,
    signoff_path: Path | str | None = None,
    wiki_path: Path | str | None = None,
) -> dict[str, int]:
    if apply:
        ensure_signoff(signoff_path)

    violations = await po.story_structure_violations()
    missing = violations["missing_acceptance_criteria"]
    unparented = violations["unparented"]
    before = {"missing_criteria": len(missing), "unparented": len(unparented)}
    print(f"Missing acceptance criteria: {len(missing)}")
    print(f"Unparented stories: {len(unparented)}")
    summary = {
        **before,
        "placeholders": 0,
        "wrappers": 0,
        "buckets": 0,
        "linked_orphans": 0,
        "writes": 0,
        "failures": 0,
    }
    items = violations["items"]
    buckets = {
        item["title"]: identifier
        for item in items
        if (item.get("title") or "").startswith(BUCKET_TITLE_PREFIX)
        and (identifier := _identifier(item))
    }
    bucket_ids = set(buckets.values())
    eligible_orphans = [
        story
        for story in unparented
        if _story_state(story) in OPEN_BACKFILL_STATES
        and not is_retro_daily_story(story)
        and (identifier := _identifier(story))
        and identifier not in bucket_ids
    ]
    eligible_missing = sum(
        _story_state(story) in PLACEHOLDER_WRITE_STATES
        and not is_retro_daily_story(story)
        and bool(identifier := _identifier(story))
        and identifier not in bucket_ids
        for story in missing
    )
    print(f"Open-state eligible missing acceptance criteria: {eligible_missing}")
    print(f"Open-state eligible unparented stories: {len(eligible_orphans)}")
    if not apply:
        if update_wiki:
            update_audit_report(wiki_path or WIKI_PATH, before=before, after=None)
        return summary

    candidate_index = epic_or_feature_candidates(items)
    for story in eligible_orphans:
        identifier = _identifier(story)
        parent_id = infer_parent_identifier(story, candidate_index)
        if not parent_id:
            title = bucket_title(bucket_key(story))
            parent_id = buckets.get(title)
            if not parent_id:
                try:
                    created = await mnemosyne_client.create_issue(
                        title,
                        BUCKET_DESCRIPTION,
                        None,
                        None,
                        [profile_label(DEFAULT_STORY_PROFILE)],
                    )
                    parent_id = created["identifier"]
                    buckets[title] = parent_id
                    bucket_ids.add(parent_id)
                    summary["buckets"] += 1
                    summary["writes"] += 1
                except Exception as exc:
                    logger.error("failed to create bucket %s: %s", title, exc)
                    summary["failures"] += 1
                    continue
        if parent_id == identifier:
            continue
        try:
            await mnemosyne_client.update_issue(identifier, parent_id=parent_id)
            summary["linked_orphans"] += 1
            summary["writes"] += 1
            logger.info("linked orphan %s to parent %s", identifier, parent_id)
        except Exception as exc:
            logger.error(
                "failed to link orphan %s to parent %s: %s", identifier, parent_id, exc
            )
            summary["failures"] += 1

    try:
        violations2 = await po.story_structure_violations()
    except Exception as exc:
        logger.error("failed to recompute story-structure violations: %s", exc)
        violations2 = violations

    now_iso = datetime.now(timezone.utc).isoformat()
    for story in violations2["missing_acceptance_criteria"]:
        identifier = _identifier(story)
        if (
            not identifier
            or identifier in bucket_ids
            or _story_state(story) not in PLACEHOLDER_WRITE_STATES
            or is_retro_daily_story(story)
        ):
            continue
        spec_id = f"specs:{identifier}"
        try:
            existing = await get_item_strict(SPEC_APP, spec_id)
        except Exception as exc:
            logger.error("failed to read po spec %s: %s", spec_id, exc)
            summary["failures"] += 1
            continue

        specs = existing if isinstance(existing, dict) else {}
        if is_placeholder_acceptance_criteria(specs.get("acceptance_criteria")):
            continue
        criteria = po.story_acceptance_criteria(story, specs)
        if is_placeholder_acceptance_criteria(
            criteria
        ) and not has_real_acceptance_criteria(criteria):
            continue

        fields = {"acceptance_criteria": PLACEHOLDER, "updated_at": now_iso}
        try:
            if isinstance(existing, dict) and existing:
                await update_item_fields(SPEC_APP, spec_id, fields)
            else:
                await put_item(
                    SPEC_APP,
                    spec_id,
                    identifier=identifier,
                    created_at=now_iso,
                    **fields,
                )
            summary["placeholders"] += 1
            summary["writes"] += 1
            logger.info("wrote placeholder acceptance criteria to %s", spec_id)
        except Exception as exc:
            logger.error("failed to write placeholder to %s: %s", spec_id, exc)
            summary["failures"] += 1

    try:
        after_violations = await po.story_structure_violations()
    except Exception as exc:
        logger.error("failed to recompute story-structure audit counts: %s", exc)
        after_violations = violations2
    if update_wiki:
        after = {
            "missing_criteria": len(after_violations["missing_acceptance_criteria"]),
            "unparented": len(after_violations["unparented"]),
        }
        update_audit_report(wiki_path or WIKI_PATH, before=before, after=after)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Apply backfill changes")
    parser.add_argument(
        "--update-wiki", action="store_true", help="Write the audit table"
    )
    parser.add_argument("--wiki", type=Path, help="Override the audit output path")
    parser.add_argument("--signoff", type=Path, help="Override the sign-off input path")
    args = parser.parse_args(argv)
    try:
        asyncio.run(
            run_backfill(
                apply=args.apply,
                update_wiki=args.update_wiki,
                wiki_path=args.wiki,
                signoff_path=args.signoff,
            )
        )
    except SignoffRequiredError as exc:
        print(exc, file=sys.stderr)
        return 1
    except Exception as exc:
        logger.error("story-structure backfill failed: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
