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

logger = logging.getLogger("backfill_story_structure")
PLACEHOLDER = "Acceptance criteria to be defined."
WRAPPER_TITLE = "Story structure backfill wrapper"
WRAPPER_DESCRIPTION = (
    "## Acceptance criteria\n"
    "- The wrapper groups legacy stories that were missing a parent "
    "so the backlog passes story-structure validation.\n"
)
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


def find_wrapper(items: list[dict]) -> dict | None:
    return next(
        (item for item in items if (item.get("title") or "").strip() == WRAPPER_TITLE),
        None,
    )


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
        "linked_orphans": 0,
        "writes": 0,
        "failures": 0,
    }
    if not apply:
        if update_wiki:
            update_audit_report(wiki_path or WIKI_PATH, before=before, after=None)
        return summary

    wrapper = find_wrapper(violations["items"])
    wrapper_id = str(wrapper.get("identifier") or "").strip() if wrapper else ""
    if unparented and wrapper is None:
        try:
            created = await mnemosyne_client.create_issue(
                WRAPPER_TITLE,
                WRAPPER_DESCRIPTION,
                None,
                None,
                [profile_label(DEFAULT_STORY_PROFILE)],
            )
            wrapper_id = created["identifier"]
            summary["wrappers"] += 1
            summary["writes"] += 1
        except Exception as exc:
            logger.error("failed to create wrapper: %s", exc)
            summary["failures"] += 1

    if wrapper_id:
        for story in unparented:
            identifier = str(story.get("identifier") or "").strip()
            if not identifier or identifier == wrapper_id:
                continue
            try:
                await mnemosyne_client.update_issue(identifier, parent_id=wrapper_id)
                summary["linked_orphans"] += 1
                summary["writes"] += 1
                logger.info("linked orphan %s to wrapper %s", identifier, wrapper_id)
            except Exception as exc:
                logger.error(
                    "failed to link orphan %s to wrapper %s: %s",
                    identifier,
                    wrapper_id,
                    exc,
                )
                summary["failures"] += 1

    try:
        violations2 = await po.story_structure_violations()
    except Exception as exc:
        logger.error("failed to recompute story-structure violations: %s", exc)
        violations2 = violations

    now_iso = datetime.now(timezone.utc).isoformat()
    for story in violations2["missing_acceptance_criteria"]:
        identifier = str(story.get("identifier") or "").strip()
        if not identifier or identifier == wrapper_id:
            continue
        spec_id = f"specs:{identifier}"
        try:
            existing = await get_item_strict(SPEC_APP, spec_id)
        except Exception as exc:
            logger.error("failed to read po spec %s: %s", spec_id, exc)
            summary["failures"] += 1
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
