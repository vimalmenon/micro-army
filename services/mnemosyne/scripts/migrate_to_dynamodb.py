"""Migrate the Mnemosyne SQLite database to the DynamoDB single-table store.

Dry-run is the default: read SQLite, build every DynamoDB item, and print the
before counts/report without writing anything. Pass ``--apply`` to write all
namespaces in batch puts and then verify counts, spot-checked issues, counters
and the sequence allocator against SQLite. Re-running overwrites the same keys,
so the migration is idempotent and never creates duplicates.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
import dynamo_store as store  # noqa: E402

DRY_RUN_LINE = "Dry run — no changes written"
BATCH_LIMIT = 25
_IDENTIFIER = re.compile(r"COM-([0-9]+)")


class MigrationVerificationError(RuntimeError):
    """Raised when post-migration parity verification finds any mismatch."""


def _unpad(identifier: str) -> str:
    match = _IDENTIFIER.fullmatch(identifier or "")
    return f"COM-{match[1].lstrip('0') or '0'}" if match else identifier


def _issue_columns(conn: sqlite3.Connection) -> set[str]:
    return {row[1] for row in conn.execute("PRAGMA table_info(issues)")}


class SourceData:
    def __init__(
        self,
        *,
        db_path: str,
        issues: list[dict],
        labels: list[tuple[str, str]],
        comments: list[dict],
        history: list[dict],
        seq_value: int,
        max_identifier: int,
    ) -> None:
        self.db_path = db_path
        self.issues = issues
        self.labels = labels
        self.comments = comments
        self.history = history
        self.seq_value = seq_value
        self.max_identifier = max_identifier


def read_sqlite(db_path: str) -> SourceData:
    """Read every issue namespace from SQLite in deterministic order."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        columns = _issue_columns(conn)
        rows = conn.execute("SELECT * FROM issues ORDER BY id").fetchall()
        label_rows = conn.execute(
            "SELECT issue_id, label FROM issue_labels ORDER BY issue_id, label"
        ).fetchall()
        labels_by_issue: dict[str, list[str]] = {}
        labels: list[tuple[str, str]] = []
        for row in label_rows:
            identifier = _unpad(row["issue_id"])
            labels.append((identifier, row["label"]))
            labels_by_issue.setdefault(identifier, []).append(row["label"])

        history_rows = conn.execute(
            "SELECT * FROM issue_history ORDER BY issue_id, at, rowid"
        ).fetchall()
        history: list[dict] = []
        seq_by_issue: dict[str, int] = {}
        latest_by_issue: dict[str, str] = {}
        for row in history_rows:
            identifier = _unpad(row["issue_id"])
            seq = seq_by_issue.get(identifier, -1) + 1
            seq_by_issue[identifier] = seq
            history.append(
                {
                    "sequence": seq,
                    "issue_id": identifier,
                    "field": row["field"],
                    "old_value": row["old_value"],
                    "new_value": row["new_value"],
                    "actor": row["actor"],
                    "at": row["at"],
                }
            )
            at = row["at"]
            if at and at > latest_by_issue.get(identifier, ""):
                latest_by_issue[identifier] = at

        issues: list[dict] = []
        for row in rows:
            identifier = _unpad(row["id"])
            raw_evidence = row["qa_evidence"] if "qa_evidence" in columns else "[]"
            try:
                evidence = json.loads(raw_evidence or "[]")
            except (TypeError, ValueError):
                evidence = []
            if not isinstance(evidence, list) or not all(
                isinstance(link, str) for link in evidence
            ):
                evidence = []
            created_at = row["created_at"]
            updated_at = latest_by_issue.get(identifier) or created_at

            def col(name: str, default=None):
                return row[name] if name in columns else default

            issues.append(
                {
                    "identifier": identifier,
                    "title": row["title"],
                    "description": row["description"],
                    "state": row["state"],
                    "priority": row["priority"],
                    "parent": _unpad(row["parent_id"]) if row["parent_id"] else None,
                    "url": row["url"] or None,
                    "created_at": created_at,
                    "created_by": col("created_by"),
                    "started_at": col("started_at"),
                    "completed_at": col("completed_at"),
                    "grooming_started_at": col("grooming_started_at"),
                    "grooming_completed_at": col("grooming_completed_at"),
                    "assignee": col("assignee") or None,
                    "linear_id": col("linear_id"),
                    "qa_verdict": col("qa_verdict"),
                    "qa_findings": col("qa_findings", ""),
                    "qa_evidence": evidence,
                    "qa_reviewed_at": col("qa_reviewed_at"),
                    "qa_reviewer": col("qa_reviewer"),
                    "qa_submission_token": col("qa_submission_token"),
                    "qa_specs_revision": col("qa_specs_revision"),
                    "labels": sorted(labels_by_issue.get(identifier, [])),
                    "updated_at": updated_at,
                }
            )

        comments = [
            {
                "issue_id": _unpad(row["issue_id"]),
                "author": row["author"],
                "body": row["body"],
                "created_at": row["created_at"],
                "source_id": row["id"],
            }
            for row in conn.execute(
                "SELECT id, issue_id, author, body, created_at "
                "FROM issue_comments ORDER BY issue_id, created_at, rowid"
            ).fetchall()
        ]
        seq_row = conn.execute("SELECT value FROM seq WHERE id='issue-seq'").fetchone()
        seq_value = int(seq_row["value"]) if seq_row else 0
    finally:
        conn.close()

    max_identifier = 0
    for issue in issues:
        match = _IDENTIFIER.fullmatch(issue["identifier"])
        if match:
            max_identifier = max(max_identifier, int(match[1]))
    return SourceData(
        db_path=db_path,
        issues=issues,
        labels=labels,
        comments=comments,
        history=history,
        seq_value=seq_value,
        max_identifier=max_identifier,
    )


def _encode(attrs: dict) -> dict:
    return store._serialize(attrs)


def build_items(source: SourceData) -> dict[str, list[dict]]:
    """Build low-level DynamoDB PutRequest payloads for every namespace."""
    issues: list[dict] = []
    state_cards: list[dict] = []
    child_links: list[dict] = []
    labels: list[dict] = []
    comments: list[dict] = []
    history: list[dict] = []

    for issue in source.issues:
        identifier = issue["identifier"]
        issue_attrs = {key: value for key, value in issue.items()}
        issues.append(
            {
                "PutRequest": {
                    "Item": {
                        **_encode(issue_attrs),
                        **store._key(store.ISSUE_APP, store.issue_key(identifier)),
                    }
                }
            }
        )
        card_attrs = {
            field: issue.get(field)
            for field in (
                "identifier",
                "title",
                "state",
                "priority",
                "parent",
                "labels",
                "created_at",
                "updated_at",
            )
        }
        state_cards.append(
            {
                "PutRequest": {
                    "Item": {
                        **_encode(card_attrs),
                        **store._key(
                            store.STATE_APP,
                            store.state_card_key(issue["state"], identifier),
                        ),
                    }
                }
            }
        )
        if issue["parent"]:
            child_links.append(
                {
                    "PutRequest": {
                        "Item": {
                            "identifier": {"S": identifier},
                            **store._key(
                                store.CHILD_APP,
                                store.child_link_key(issue["parent"], identifier),
                            ),
                        }
                    }
                }
            )

    for identifier, label in source.labels:
        labels.append(
            {
                "PutRequest": {
                    "Item": {
                        "identifier": {"S": identifier},
                        **store._key(
                            store.LABEL_APP,
                            store.label_item_key(label, identifier),
                        ),
                    }
                }
            }
        )

    for index, comment in enumerate(source.comments):
        at = comment["created_at"] or ""
        source_id = comment.get("source_id") or ""
        prefix = comment["issue_id"] + "#"
        if source_id.startswith(prefix) and len(source_id) > len(prefix):
            suffix = source_id[len(prefix) :]
        else:
            suffix = f"migrate-{index:09d}"
        attrs = {
            "issue_id": comment["issue_id"],
            "author": comment["author"],
            "body": comment["body"],
            "created_at": comment["created_at"],
        }
        comments.append(
            {
                "PutRequest": {
                    "Item": {
                        **_encode(attrs),
                        **store._key(
                            store.COMMENT_APP,
                            store.comment_key(comment["issue_id"], at, suffix),
                        ),
                    }
                }
            }
        )

    for entry in source.history:
        identifier = entry["issue_id"]
        attrs = {
            "issue_id": identifier,
            "field": entry["field"],
            "old_value": entry["old_value"],
            "new_value": entry["new_value"],
            "actor": entry["actor"],
            "at": entry["at"],
        }
        history.append(
            {
                "PutRequest": {
                    "Item": {
                        **_encode(attrs),
                        **store._key(
                            store.HISTORY_APP,
                            store.history_key(identifier, entry["sequence"]),
                        ),
                    }
                }
            }
        )

    counters = expected_counters(source)
    counter_items = [
        {
            "PutRequest": {
                "Item": {
                    "value": {"N": str(value)},
                    **store._key(store.COUNTER_APP, counter_id),
                }
            }
        }
        for counter_id, value in sorted(counters.items())
        if value
    ]
    seq_items = [
        {
            "PutRequest": {
                "Item": {
                    "value": {"N": str(source.max_identifier)},
                    **store._key(store.SEQ_APP, store.ISSUE_SEQ_ID),
                }
            }
        }
    ]
    return {
        store.ISSUE_APP: issues,
        store.STATE_APP: state_cards,
        store.LABEL_APP: labels,
        store.CHILD_APP: child_links,
        store.COMMENT_APP: comments,
        store.HISTORY_APP: history,
        store.COUNTER_APP: counter_items,
        store.SEQ_APP: seq_items,
    }


def expected_counters(source: SourceData) -> dict[str, int]:
    """Recompute every counter from the SQLite issue/label/history rows."""
    counters: dict[str, int] = {"total": len(source.issues)}
    for issue in source.issues:
        key = f"state#{issue['state']}"
        counters[key] = counters.get(key, 0) + 1
    for _, label in source.labels:
        key = f"label#{label}"
        counters[key] = counters.get(key, 0) + 1
    last_seq: dict[str, int] = {}
    for entry in source.history:
        last_seq[entry["issue_id"]] = entry["sequence"]
    for identifier, seq in last_seq.items():
        if seq > 0:
            counters[f"history#{store.pad_identifier(identifier)}"] = seq
    return counters


def expected_counts(source: SourceData) -> dict[str, int]:
    return {
        store.ISSUE_APP: len(source.issues),
        store.STATE_APP: len(source.issues),
        store.LABEL_APP: len(source.labels),
        store.CHILD_APP: sum(1 for issue in source.issues if issue["parent"]),
        store.COMMENT_APP: len(source.comments),
        store.HISTORY_APP: len(source.history),
    }


def _flush(client, table: str, requests: list[dict]) -> int:
    written = 0
    for offset in range(0, len(requests), BATCH_LIMIT):
        chunk = requests[offset : offset + BATCH_LIMIT]
        pending = {table: chunk}
        while pending:
            response = client.batch_write_item(RequestItems=pending)
            unprocessed = response.get("UnprocessedItems") or {}
            pending = {t: items for t, items in unprocessed.items() if items}
        written += len(chunk)
    return written


def _scan_app(client, app: str) -> list[dict]:
    items: list[dict] = []
    start = {}
    expression = "#app = :app"
    names = {"#app": "app"}
    values = {":app": {"S": app}}
    while True:
        page = client.query(
            TableName=config.settings.dynamo_table_name,
            KeyConditionExpression=expression,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ConsistentRead=True,
            **start,
        )
        items.extend(page.get("Items", ()))
        key = page.get("LastEvaluatedKey")
        if not key:
            return items
        start = {"ExclusiveStartKey": key}


def verify_target(
    source: SourceData, client, *, spot_check: int = 10
) -> dict[str, object]:
    """Verify counts, sampled issues field-by-field, counters and seq."""
    expected = expected_counts(source)
    actual = {app: len(_scan_app(client, app)) for app in expected}
    errors: list[str] = []
    for app, want in expected.items():
        got = actual[app]
        if got != want:
            errors.append(f"{app} count mismatch: expected {want}, got {got}")

    sampled = source.issues
    if spot_check > 0 and len(source.issues) > spot_check:
        if spot_check == 1:
            sampled = [source.issues[0]]
        else:
            step = (len(source.issues) - 1) / (spot_check - 1)
            sampled = [source.issues[round(i * step)] for i in range(spot_check)]
    elif spot_check <= 0:
        sampled = []
    for expected_issue in sampled:
        got = store.get_issue(expected_issue["identifier"], client=client)
        expected_for_compare = store._with_lifecycle_fields(dict(expected_issue))
        if got != expected_for_compare:
            errors.append(
                f"issue {expected_issue['identifier']} field mismatch: "
                f"expected {expected_for_compare!r}, got {got!r}"
            )

    want_counters = {
        key: value for key, value in expected_counters(source).items() if value
    }
    got_counters = {
        item["id"]["S"]: int(item["value"]["N"])
        for item in _scan_app(client, store.COUNTER_APP)
    }
    if got_counters != want_counters:
        errors.append(f"counter mismatch: expected {want_counters}, got {got_counters}")

    seq_item = client.get_item(
        TableName=config.settings.dynamo_table_name,
        Key=store._key(store.SEQ_APP, store.ISSUE_SEQ_ID),
        ConsistentRead=True,
    ).get("Item")
    got_seq = int(seq_item["value"]["N"]) if seq_item else None
    if got_seq != source.max_identifier:
        errors.append(f"seq mismatch: expected {source.max_identifier}, got {got_seq}")
    if errors:
        raise MigrationVerificationError("; ".join(errors))
    return {
        "counts": actual,
        "spot_checked": [issue["identifier"] for issue in sampled],
        "counters": len(want_counters),
        "seq": got_seq,
    }


def _report(
    source: SourceData,
    *,
    applied: bool,
    before: dict[str, int],
    after: dict[str, int] | None,
    verification: dict[str, object] | None,
) -> str:
    lines = [
        "Mnemosyne SQLite → DynamoDB migration report",
        f"Mode: {'APPLY' if applied else 'DRY-RUN (no writes)'}",
        f"Source: {source.db_path}",
        f"Table: {config.settings.dynamo_table_name}",
        "",
        f"{'Namespace':<34}{'Before':>10}{'After':>10}",
    ]
    rows = [
        ("issues", store.ISSUE_APP),
        ("labels", store.LABEL_APP),
        ("comments", store.COMMENT_APP),
        ("history", store.HISTORY_APP),
        ("state_cards", store.STATE_APP),
        ("child_links", store.CHILD_APP),
    ]
    for label, app in rows:
        before_count = before[app]
        after_text = "-" if not applied or after is None else str(after[app])
        lines.append(f"{label:<34}{before_count:>10}{after_text:>10}")
    lines.append(
        f"{'seq (issue-seq)':<34}{source.seq_value:>10}"
        f"{('-' if not applied else str(source.max_identifier)):>10}"
    )
    lines.append("")
    if not applied:
        lines.append(DRY_RUN_LINE)
    elif verification is not None:
        lines.extend(
            [
                "Verification:",
                f"- namespace counts: PASS {verification['counts']}",
                f"- field-by-field spot-check: PASS "
                f"({len(verification['spot_checked'])} issues: "
                f"{', '.join(verification['spot_checked'][:10])})",
                f"- counters equal recomputed totals: PASS "
                f"({verification['counters']} counters)",
                f"- seq equals max identifier: PASS " f"(COM-{source.max_identifier})",
            ]
        )
    return "\n".join(lines)


def run_migration(
    *,
    db_path: str | None = None,
    apply: bool = False,
    client=None,
    spot_check: int = 10,
) -> dict[str, object]:
    """Run the migration (dry-run unless apply=True) and print the report."""
    path = db_path or config.settings.db_path
    source = read_sqlite(path)
    before = expected_counts(source)
    items = build_items(source)
    if not apply:
        report = _report(
            source, applied=False, before=before, after=None, verification=None
        )
        print(report)
        return {
            "applied": False,
            "before": before,
            "after": None,
            "seq": source.seq_value,
            "max_identifier": source.max_identifier,
            "report": report,
        }

    client = client if client is not None else store.get_client()
    store.ensure_table(client)
    table = config.settings.dynamo_table_name
    for app_items in items.values():
        _flush(client, table, app_items)
    verification = verify_target(source, client, spot_check=spot_check)
    after = {app: int(verification["counts"][app]) for app in before}
    report = _report(
        source,
        applied=True,
        before=before,
        after=after,
        verification=verification,
    )
    print(report)
    return {
        "applied": True,
        "before": before,
        "after": after,
        "seq": verification["seq"],
        "max_identifier": source.max_identifier,
        "verification": verification,
        "report": report,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Migrate Mnemosyne SQLite to DynamoDB (default: dry-run)"
    )
    parser.add_argument(
        "--db", default=None, help="SQLite database path (default: MNEMOSYNE_DB_PATH)"
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write items to DynamoDB and verify parity (default: dry-run)",
    )
    parser.add_argument(
        "--spot-check",
        type=int,
        default=10,
        help="number of issues to field-check after apply (default: 10)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        run_migration(db_path=args.db, apply=args.apply, spot_check=args.spot_check)
    except MigrationVerificationError as exc:
        print(f"MIGRATION FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
