"""Backfill story structure in Clio KV with dry-run and apply modes.

Scans story records (app="story"), reports stories missing acceptance
criteria and unparented (orphan) stories, and with --apply writes an
acceptance-criteria placeholder to main stories and groups orphans under
a main-story wrapper. Dry-run is the default and makes zero writes.
"""

import argparse
import asyncio
import copy
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

STORY_APP = "story"
WRAPPER_ID = "main-story:backfill"
PLACEHOLDER = "Acceptance criteria to be defined."
CLIO_URL = os.getenv("CLIO_SVC_URL", "http://clio:8000")


def _resolve_story_structure_wiki(
    env_path: str | None = None,
    module_file: str | Path | None = None,
) -> Path:
    """Resolve the story-structure wiki path for repo and container layouts.

    STORY_STRUCTURE_WIKI wins when set. Otherwise use the repo root for the
    source layout (``<repo>/services/clio/src/...``) and fall back safely to
    the service root when the module has fewer parents (``/app/src/...`` in
    the container image), avoiding IndexError on shallow paths.
    """
    if env_path is None:
        env_path = os.getenv("STORY_STRUCTURE_WIKI")
    if env_path:
        return Path(env_path)
    resolved = Path(module_file or __file__).resolve()
    parents = resolved.parents
    if len(parents) > 3:
        base = parents[3]
    elif len(parents) > 1:
        base = parents[1]
    else:
        base = parents[0]
    return base / "wiki" / "story-structure.md"


SIGNOFF_PATH = _resolve_story_structure_wiki()
SIGNOFF_FORBIDDEN = ("pending", "todo", "tbd", "required", "template", "awaiting")
HESTIA_URL = os.getenv("HESTIA_URL", "http://hestia:8000")
HESTIA_TOKEN = os.getenv("HESTIA_ADMIN_TOKEN", os.getenv("HESTIA_API_KEY", ""))
AUDIT_HEADING = "## Backfill audit report"
AUDIT_DATA_RE = re.compile(r"<!--\s*backfill-audit:\s*(\{.*?\})\s*-->", re.DOTALL)
_SNAKE_CASE_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class SignoffRequiredError(RuntimeError):
    """Raised when --apply is attempted without recorded PO/Oracle sign-off."""


def _recorded_roles(text: str) -> set[str]:
    section = text
    match = re.search(r"(?im)^##\s+sign-off\s*$(.*?)(?=^##\s|\Z)", text, re.DOTALL)
    if match:
        section = match.group(1)
    recorded: set[str] = set()
    for role in ("PO", "Oracle"):
        pattern = re.compile(
            rf"(?im)^\s*[-*]?\s*{role}\s*(?:sign[- ]?off)?\s*[:=]\s*(.+?)\s*$"
        )
        for line in pattern.finditer(section):
            value = line.group(1).strip()
            lowered = value.lower()
            if value and not any(word in lowered for word in SIGNOFF_FORBIDDEN):
                recorded.add(role)
                break
    return recorded


def check_signoff(path: Path | str | None = None) -> list[str]:
    """Return missing roles (PO/Oracle) from env sign-off or wiki section."""
    signoff_path = Path(path) if path is not None else SIGNOFF_PATH
    recorded: set[str] = set()
    env_signoff = (
        os.getenv("BACKFILL_SIGNOFF", "").replace(";", "\n").replace("|", "\n")
    )
    if env_signoff.strip():
        recorded |= _recorded_roles(env_signoff)
    if signoff_path.is_file():
        recorded |= _recorded_roles(
            signoff_path.read_text(encoding="utf-8", errors="ignore")
        )
    return [role for role in ("PO", "Oracle") if role not in recorded]


def ensure_signoff(path: Path | str | None = None) -> None:
    """Raise SignoffRequiredError unless PO and Oracle sign-off are recorded."""
    missing = check_signoff(path)
    if missing:
        raise SignoffRequiredError(
            "Apply mode requires recorded PO and Oracle sign-off in "
            "wiki/story-structure.md; missing sign-off: "
            + ", ".join(missing)
            + ". Add approved PO and Oracle sign-off entries before running --apply."
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _story_id(story: dict[str, Any]) -> str:
    return str(story.get("identifier") or story.get("id") or "")


def build_backfill_record(
    story: dict[str, Any], *, now: str | None = None
) -> dict[str, Any]:
    """Validate a story and return a detached, timestamped record ready to write."""
    if not isinstance(story, dict):
        raise ValueError("story must be a dict")
    story_id = _story_id(story)
    if not story_id:
        raise ValueError("story is missing an id or identifier")

    item = copy.deepcopy(story)
    item.setdefault("app", STORY_APP)
    item.setdefault("id", story_id)
    for field in ("app", "id"):
        if not isinstance(item[field], str) or not item[field].strip():
            raise ValueError(f"{field} must be a non-empty string")
    for field in ("created_at", "updated_at"):
        if field in item:
            try:
                datetime.fromisoformat(str(item[field]).replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(
                    f"{field} must be a valid ISO timestamp: {exc}"
                ) from exc

    timestamp = now or _now()
    item.setdefault("created_at", timestamp)
    item["updated_at"] = timestamp
    return item


def _is_wrapper(story: dict[str, Any]) -> bool:
    return bool(story.get("main_story")) or _story_id(story) == WRAPPER_ID


def _has_criteria(story: dict[str, Any]) -> bool:
    value = story.get("acceptance_criteria")
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(str(item).strip() for item in value)
    return False


def _validate_iso_timestamp(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty ISO timestamp string")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be a valid ISO timestamp: {value!r}") from exc
    return value


def _validate_record(item: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError("record must be a dict")
    for key in item:
        if not isinstance(key, str) or not _SNAKE_CASE_FIELD_RE.fullmatch(key):
            raise ValueError(f"field {key} must be snake_case")
    for field in ("app", "id"):
        value = item.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
    parent = item.get("parent")
    if parent is not None and not isinstance(parent, str):
        raise ValueError("parent must be a string or null")
    if "acceptance_criteria" in item:
        criteria = item["acceptance_criteria"]
        if not (
            (isinstance(criteria, str) and criteria.strip())
            or (
                isinstance(criteria, (list, tuple))
                and any(entry and str(entry).strip() for entry in criteria)
            )
        ):
            raise ValueError(
                "acceptance_criteria must be a non-empty string or contain "
                "a non-empty list or tuple element"
            )
    _validate_iso_timestamp(item.get("created_at"), "created_at")
    _validate_iso_timestamp(item.get("updated_at"), "updated_at")
    if "main_story" in item and not isinstance(item["main_story"], bool):
        raise ValueError("main_story must be a bool")
    return item


def build_story_record(
    story: dict[str, Any],
    *,
    now: str | None = None,
    acceptance_criteria: str | None = None,
    parent: str | None = None,
) -> dict[str, Any]:
    """Build and validate a complete story record in memory without changing the source.

    ``story`` is the source record. ``now`` supplies the update timestamp
    (defaulting to the current UTC time). ``acceptance_criteria`` and ``parent``
    override those fields when provided. ``started_at`` is copied unchanged,
    including when it is null.

    Return the validated copy, or raise ValueError for invalid fields.
    """
    if not isinstance(story, dict):
        raise ValueError("story must be a dict")
    story_id = _story_id(story)
    if not story_id:
        raise ValueError("story is missing an id or identifier")
    for field in ("created_at", "updated_at"):
        if field in story:
            _validate_iso_timestamp(story[field], field)
    timestamp = _validate_iso_timestamp(
        now if now is not None else _now(), "updated_at"
    )
    item = copy.deepcopy(story)
    item.setdefault("app", STORY_APP)
    item.setdefault("id", story_id)
    item.setdefault("identifier", story_id)
    if acceptance_criteria is not None:
        item["acceptance_criteria"] = acceptance_criteria
    if parent is not None:
        if not isinstance(parent, str) or not parent.strip():
            raise ValueError("parent must be a non-empty string")
        item["parent"] = parent
    item.setdefault("created_at", timestamp)
    item["updated_at"] = timestamp
    return _validate_record(item)


def build_wrapper_record(*, now: str | None = None) -> dict[str, Any]:
    """Return a validated wrapper built in memory with matching ISO timestamps."""
    timestamp = _validate_iso_timestamp(
        now if now is not None else _now(), "updated_at"
    )
    return _validate_record(
        {
            "app": STORY_APP,
            "id": WRAPPER_ID,
            "identifier": WRAPPER_ID,
            "title": "Main story wrapper",
            "main_story": True,
            "acceptance_criteria": PLACEHOLDER,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
    )


async def fetch_compliance_counts() -> dict[str, int]:
    """Fetch missing-criteria and unparented counts from Hestia compliance."""
    url = f"{HESTIA_URL.rstrip('/')}/po/story-structure/compliance"
    headers = {"Authorization": f"Bearer {HESTIA_TOKEN}"} if HESTIA_TOKEN else {}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers=headers)
    if resp.status_code != 200:
        raise RuntimeError(f"compliance endpoint returned {resp.status_code}")
    data = resp.json() if isinstance(resp.json(), dict) else {}
    return {
        "missing_criteria": int(data.get("missing_acceptance_criteria", 0) or 0),
        "unparented": int(data.get("unparented", 0) or 0),
    }


def _normalise_counts(counts: dict[str, Any]) -> dict[str, int]:
    return {
        "missing_criteria": int(
            counts.get(
                "missing_criteria",
                counts.get("missing_acceptance_criteria", counts.get("missing", 0)),
            )
            or 0
        ),
        "unparented": int(
            counts.get("unparented", counts.get("unparented_stories", 0)) or 0
        ),
    }


def _render_audit_section(state: dict[str, Any]) -> str:
    before = state.get("before") or {}
    after = state.get("after") or {}

    def cell(entry: dict[str, Any], key: str) -> str:
        return str(entry[key]) if key in entry else "—"

    lines = [
        AUDIT_HEADING,
        "",
        f"<!-- backfill-audit: {json.dumps(state, sort_keys=True)} -->",
        "",
        "| Metric | Before (dry-run) | After (apply) |",
        "| --- | --- | --- |",
        "| Missing acceptance criteria | "
        f"{cell(before, 'missing_criteria')} | {cell(after, 'missing_criteria')} |",
        "| Unparented stories | "
        f"{cell(before, 'unparented')} | {cell(after, 'unparented')} |",
    ]
    timestamps = []
    if before.get("at"):
        timestamps.append(f"Before recorded {before['at']}")
    if after.get("at"):
        timestamps.append(f"after recorded {after['at']}")
    if timestamps:
        lines.extend(["", "_" + "; ".join(timestamps) + "_"])
    return "\n".join(lines)


def update_audit_report(
    wiki_path: Path | str | None,
    *,
    phase: str,
    counts: dict[str, Any],
    timestamp: str | None = None,
    before_counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append/update the before/after audit table in wiki/story-structure.md."""
    path = Path(wiki_path) if wiki_path is not None else SIGNOFF_PATH
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    match = AUDIT_DATA_RE.search(text)
    state: dict[str, Any] = {}
    if match:
        try:
            loaded = json.loads(match.group(1))
            if isinstance(loaded, dict):
                state = loaded
        except json.JSONDecodeError:
            state = {}
    if before_counts is not None and "before" not in state:
        state["before"] = {
            **_normalise_counts(before_counts),
            "at": state.get("before", {}).get("at") or timestamp or _now(),
        }
    entry = {**_normalise_counts(counts), "at": timestamp or _now()}
    state[phase] = entry
    section = _render_audit_section(state)
    existing = re.search(rf"(?ms)^{re.escape(AUDIT_HEADING)}\s*$.*?(?=^##\s|\Z)", text)
    if existing:
        text = text[: existing.start()] + section + text[existing.end() :]
    else:
        text = text.rstrip() + "\n\n" + section + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return state


async def fetch_stories() -> list[dict[str, Any]]:
    """Scan Clio for story records."""
    url = f"{CLIO_URL.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_names": {"#app": "app"},
                "expression_attr_values": {":app_val": STORY_APP},
                "limit": 200,
            },
        )
    if resp.status_code != 200:
        raise RuntimeError(f"clio scan returned {resp.status_code}")
    data = resp.json()
    items = data.get("items") if isinstance(data, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


async def put_item(item: dict[str, Any]) -> dict[str, Any]:
    """Write one item to Clio KV."""
    url = f"{CLIO_URL.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item)
    if resp.status_code != 200:
        raise RuntimeError(f"clio put item returned {resp.status_code}")
    data = resp.json()
    return data.get("item", item) if isinstance(data, dict) else item


def _find_missing_criteria(stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        story
        for story in stories
        if not _is_wrapper(story) and not _has_criteria(story)
    ]


def _find_orphans(stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        story
        for story in stories
        if not _is_wrapper(story)
        and not str(story.get("parent") or "").strip()
        and _story_id(story)
    ]


def _existing_wrapper(stories: list[dict[str, Any]]) -> dict[str, Any] | None:
    for story in stories:
        if _is_wrapper(story):
            return story
    return None


async def run_backfill(
    *,
    apply: bool = False,
    signoff_path: Path | str | None = None,
    wiki_path: Path | str | None = None,
) -> dict[str, int]:
    """Run the story-structure backfill; dry-run unless apply=True."""
    if apply:
        ensure_signoff(signoff_path)
    try:
        stories = await fetch_stories()
    except Exception as exc:
        logger.error("failed to fetch stories from Clio: %s", exc)
        raise
    missing = _find_missing_criteria(stories)
    orphans = _find_orphans(stories)
    before_counts = {"missing_criteria": len(missing), "unparented": len(orphans)}
    print(f"Missing acceptance criteria: {len(missing)}")
    print(f"Unparented stories: {len(orphans)}")
    summary = {
        "missing_criteria": len(missing),
        "orphans": len(orphans),
        "placeholders": 0,
        "wrappers": 0,
        "linked_orphans": 0,
        "writes": 0,
        "failures": 0,
    }
    if not apply:
        update_audit_report(wiki_path, phase="before", counts=before_counts)
        return summary

    now = _now()
    updated_stories = {}
    invalid_stories = set()
    for story in missing:
        try:
            item = build_story_record(story, now=now, acceptance_criteria=PLACEHOLDER)
        except Exception as exc:
            logger.error(
                "failed to build backfill record for %s: %s",
                _story_id(story) or "<unknown>",
                exc,
            )
            summary["failures"] += 1
            invalid_stories.add(id(story))
            continue
        try:
            await put_item(item)
        except Exception as exc:
            logger.error(
                "failed to add acceptance criteria placeholder to %s: %s",
                _story_id(story),
                exc,
            )
            summary["failures"] += 1
            continue
        updated_stories[id(story)] = item
        summary["placeholders"] += 1
        summary["writes"] += 1
        logger.info("added acceptance criteria placeholder to %s", _story_id(story))

    orphans = [story for story in orphans if id(story) not in invalid_stories]
    wrapper = _existing_wrapper(stories)
    wrapper_id = _story_id(wrapper) if wrapper else ""
    if not wrapper and orphans:
        try:
            wrapper_item = build_wrapper_record(now=now)
        except Exception as exc:
            logger.error("failed to build main-story wrapper %s: %s", WRAPPER_ID, exc)
            summary["failures"] += 1
        else:
            try:
                await put_item(wrapper_item)
            except Exception as exc:
                logger.error(
                    "failed to create main-story wrapper %s: %s", WRAPPER_ID, exc
                )
                summary["failures"] += 1
            else:
                wrapper_id = WRAPPER_ID
                summary["wrappers"] += 1
                summary["writes"] += 1
                logger.info("created main-story wrapper %s", wrapper_id)

    if wrapper_id:
        for story in orphans:
            source = updated_stories.get(id(story), story)
            try:
                item = build_story_record(source, now=now, parent=wrapper_id)
            except Exception as exc:
                logger.error(
                    "failed to build orphan link record for %s: %s",
                    _story_id(story),
                    exc,
                )
                summary["failures"] += 1
                continue
            try:
                await put_item(item)
            except Exception as exc:
                logger.error(
                    "failed to link orphan %s to wrapper %s: %s",
                    _story_id(story),
                    wrapper_id,
                    exc,
                )
                summary["failures"] += 1
                continue
            summary["linked_orphans"] += 1
            summary["writes"] += 1
            logger.info("linked orphan %s to wrapper %s", _story_id(story), wrapper_id)

    try:
        after_counts = await fetch_compliance_counts()
    except Exception as exc:  # noqa: BLE001 — audit fetch must not break apply
        logger.error("failed to fetch compliance counts after apply: %s", exc)
        after_counts = before_counts
    update_audit_report(
        wiki_path,
        phase="after",
        counts=after_counts,
        before_counts=before_counts,
    )
    print(
        f"Wrote {summary['writes']} items: {summary['placeholders']} placeholders, "
        f"{summary['wrappers']} wrappers, {summary['linked_orphans']} linked orphans"
    )
    return summary


async def run_pipeline(
    *,
    apply: bool = False,
    signoff_path: Path | str | None = None,
    wiki_path: Path | str | None = None,
) -> int:
    """Run the backfill pipeline and return the number of writes performed."""
    summary = await run_backfill(
        apply=apply, signoff_path=signoff_path, wiki_path=wiki_path
    )
    return int(summary.get("writes", 0))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill story structure in Clio KV")
    parser.add_argument(
        "--apply", action="store_true", help="write changes (default: dry-run)"
    )
    args = parser.parse_args(argv)
    try:
        summary = asyncio.run(run_backfill(apply=args.apply))
    except SignoffRequiredError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        logger.error("backfill run failed: %s", exc)
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    if args.apply:
        writes = summary.get("writes", 0) if isinstance(summary, dict) else 0
        print(f"Applied {writes} changes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
