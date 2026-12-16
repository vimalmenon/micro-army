"""Linear -> Mnemosyne importer + verification diff (Mnemosyne S3)."""

import argparse
import asyncio
import logging
import re
from collections import Counter

import linear_client
import mnemosyne_client

logger = logging.getLogger(__name__)

SPOT_CHECK_SIZE = 20
_IMPORT_CHUNK = 100


def _to_import_payload(issue: dict) -> dict:
    return {
        "identifier": issue.get("identifier"),
        "title": issue.get("title") or "",
        "description": issue.get("description") or "",
        "state": issue.get("state") or "Backlog",
        "priority": issue.get("priority"),
        "parent_id": issue.get("parent"),
        "url": issue.get("url"),
        "created_at": issue.get("created_at"),
        "started_at": issue.get("started_at"),
        "completed_at": issue.get("completed_at"),
        "assignee": issue.get("assignee"),
        "linear_id": issue.get("linear_id"),
        "labels": issue.get("labels") or [],
        "comments": issue.get("comments") or [],
    }


async def run_import() -> dict:
    issues = await linear_client.fetch_all_issues()
    imported = updated = 0

    for offset in range(0, len(issues), _IMPORT_CHUNK):
        chunk = issues[offset : offset + _IMPORT_CHUNK]
        result = await mnemosyne_client.import_issues(
            [_to_import_payload(issue) for issue in chunk]
        )
        imported += result["imported"]
        updated += result["updated"]

    logger.info("Linear import finished: %d imported, %d updated", imported, updated)
    return {"imported": imported, "updated": updated, "total": len(issues)}


def _identifier_number(identifier: str) -> int | None:
    match = re.fullmatch(r"COM-(\d+)", identifier)
    return int(match[1]) if match else None


def verify(linear_issues: list[dict], mnemosyne_issues: list[dict]) -> dict:
    mismatches = []
    linear_count = len(linear_issues)
    mnemosyne_count = len(mnemosyne_issues)
    if linear_count != mnemosyne_count:
        mismatches.append(
            f"Total count: Linear={linear_count}, Mnemosyne={mnemosyne_count}"
        )

    linear_states = Counter(str(issue.get("state")) for issue in linear_issues)
    mnemosyne_states = Counter(str(issue.get("state")) for issue in mnemosyne_issues)
    for state in sorted(linear_states.keys() | mnemosyne_states.keys()):
        if linear_states[state] != mnemosyne_states[state]:
            mismatches.append(
                f"State {state!r}: Linear={linear_states[state]}, "
                f"Mnemosyne={mnemosyne_states[state]}"
            )

    linear_numbers = sorted(
        number
        for issue in linear_issues
        if (number := _identifier_number(issue.get("identifier") or "")) is not None
    )
    mnemosyne_numbers = {
        number
        for issue in mnemosyne_issues
        if (number := _identifier_number(issue.get("identifier") or "")) is not None
    }
    missing = [
        f"COM-{number}" for number in linear_numbers if number not in mnemosyne_numbers
    ]
    if missing:
        mismatches.append(f"Identifiers missing from Mnemosyne: {', '.join(missing)}")

    by_identifier = {issue.get("identifier"): issue for issue in mnemosyne_issues}
    sample = sorted(linear_issues, key=lambda issue: issue.get("identifier") or "")[
        :SPOT_CHECK_SIZE
    ]
    for issue in sample:
        identifier = issue.get("identifier")
        other = by_identifier.get(identifier)
        if other is None:
            mismatches.append(f"Spot check {identifier}: issue missing from Mnemosyne")
            continue

        for field in ("title", "state", "priority", "labels"):
            expected, actual = issue.get(field), other.get(field)
            # Mnemosyne does not preserve label order.
            if field == "labels" and expected is not None and actual is not None:
                expected, actual = sorted(expected), sorted(actual)
            if expected != actual:
                mismatches.append(
                    f"Spot check {identifier} {field}: "
                    f"Linear={expected!r}, Mnemosyne={actual!r}"
                )

    return {
        "pass": not mismatches,
        "linear_count": linear_count,
        "mnemosyne_count": mnemosyne_count,
        "linear_states": dict(linear_states),
        "mnemosyne_states": dict(mnemosyne_states),
        "identifier_min": linear_numbers[0] if linear_numbers else None,
        "identifier_max": linear_numbers[-1] if linear_numbers else None,
        "spot_checks": len(sample),
        "mismatches": mismatches,
    }


async def run_verification() -> dict:
    linear = await linear_client.fetch_all_issues()
    mnemosyne = await mnemosyne_client.get_backlog()
    return verify(linear, mnemosyne)


async def run_import_and_verify() -> dict:
    summary = await run_import()
    report = await run_verification()
    report["import"] = summary
    return report


def _format_report(report: dict) -> str:
    lines = [
        f"Verification: {'PASS' if report['pass'] else 'FAIL'}",
        f"  Linear issues: {report['linear_count']}",
        f"  Mnemosyne issues: {report['mnemosyne_count']}",
        f"  Identifier range: {report['identifier_min']} .. {report['identifier_max']}",
    ]
    if "import" in report:
        lines.append(f"  Import: {report['import']}")

    lines.append("  Per-state counts:")
    linear_states = report["linear_states"]
    mnemosyne_states = report["mnemosyne_states"]
    for state in sorted(linear_states.keys() | mnemosyne_states.keys()):
        lines.append(
            f"    {state:16s} linear={linear_states.get(state, 0)} "
            f"mnemosyne={mnemosyne_states.get(state, 0)}"
        )

    if report["mismatches"]:
        lines.append("  Mismatches:")
        lines.extend(f"    - {message}" for message in report["mismatches"])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(
        run_verification() if args.verify_only else run_import_and_verify()
    )
    print(_format_report(report))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
