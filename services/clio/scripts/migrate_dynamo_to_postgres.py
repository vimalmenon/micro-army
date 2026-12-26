"""COM-27 one-off ETL: migrate the DynamoDB ``vimal`` table to PostgreSQL KV.

Exports every item from the DynamoDB ``vimal`` table (all app partitions,
approximately 60 partitions / 92,566 items / 69 MB at migration time) and
imports it into the Clio PostgreSQL KV table shaped by COM-26:

    CREATE TABLE <table> (
        app  TEXT NOT NULL,
        id   TEXT NOT NULL,
        data JSONB NOT NULL,
        PRIMARY KEY (app, id)
    );

Dry-run is the default: scan DynamoDB (or read a previously exported snapshot),
print partition counts and a deterministic SHA-256 checksum without touching
PostgreSQL. ``--apply`` writes a gzipped JSONL snapshot + manifest first, then
upserts every record in batches and verifies row-count + checksum parity.
``--verify`` re-checks an existing target without writing. ``--rollback``
deletes the migrated keys using the export snapshot.

Secrets are never printed: database URLs are redacted from error output.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import re
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

DRY_RUN_LINE = "Dry run — no changes written"
DEFAULT_DYNAMO_TABLE = "vimal"
DEFAULT_PG_TABLE = "clio_kv"
DEFAULT_EXPORT_FILE = "vimal-dynamo-export.jsonl.gz"
MANIFEST_SUFFIX = ".manifest.json"
BATCH_SIZE = 500
EXPORT_FORMAT = "clio-dynamo-vimal-export/v1"
_TABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class MigrationVerificationError(RuntimeError):
    """Raised when row-count or checksum parity verification finds a mismatch."""

    def __init__(self, message: str, report: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.report = report


@dataclass(frozen=True)
class Record:
    """One KV item keyed by (app, id) with the original item stored in data."""

    app: str
    id: str
    data: dict[str, Any]


def _to_json_value(value: Any) -> Any:
    """Convert DynamoDB values into JSON-safe values without losing integers."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        if value.is_finite() and value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, set):
        return sorted(
            (_to_json_value(item) for item in value),
            key=lambda item: json.dumps(item, sort_keys=True, default=_to_json_value),
        )
    if isinstance(value, (list, tuple)):
        return [_to_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _to_json_value(item) for key, item in value.items()}
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _json_default(value: Any) -> Any:
    """json.dumps hook for DynamoDB values."""
    return _to_json_value(value)


def canonical_json(value: Any) -> str:
    """Return a stable compact JSON string used for storage and checksums."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=_json_default,
    )


def normalize_item(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize a DynamoDB item into plain JSON-compatible Python values."""
    return json.loads(json.dumps(item, default=_json_default, sort_keys=True))


def make_record(item: dict[str, Any]) -> Record:
    """Build a KV record from one DynamoDB item (app partition + id sort key)."""
    if not isinstance(item, dict):
        raise ValueError("DynamoDB item must be a dictionary")
    raw_app = item.get("app")
    if raw_app is None or str(raw_app) == "":
        raise ValueError("DynamoDB item is missing the app partition key")
    raw_id = item.get("id")
    record_id = "" if raw_id is None else str(raw_id)
    return Record(app=str(raw_app), id=record_id, data=normalize_item(item))


def iter_dynamo_scan(table: Any) -> Iterator[dict[str, Any]]:
    """Yield every item from a boto3 DynamoDB Table scan across all pages."""
    kwargs: dict[str, Any] = {}
    while True:
        response = table.scan(**kwargs)
        for item in response.get("Items") or []:
            yield item
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return
        kwargs["ExclusiveStartKey"] = last_key


def create_dynamo_table(
    table_name: str,
    *,
    endpoint_url: str | None = None,
    region_name: str | None = None,
    session: Any | None = None,
) -> Any:
    """Create a boto3 DynamoDB Table handle for the source table."""
    import boto3

    resource_kwargs: dict[str, Any] = {
        "region_name": region_name or os.getenv("AWS_REGION") or "us-east-1"
    }
    if endpoint_url:
        resource_kwargs["endpoint_url"] = endpoint_url
    resource = (session or boto3).resource("dynamodb", **resource_kwargs)
    return resource.Table(table_name)


def records_from_items(items: Iterable[dict[str, Any]]) -> list[Record]:
    """Convert scanned DynamoDB items into deterministic KV records."""
    return sorted(
        (make_record(item) for item in items),
        key=lambda record: (record.app, record.id),
    )


def load_source_records(
    *,
    table_name: str = DEFAULT_DYNAMO_TABLE,
    endpoint_url: str | None = None,
    region_name: str | None = None,
    input_file: str | Path | None = None,
    table: Any | None = None,
    apps: Sequence[str] | None = None,
) -> list[Record]:
    """Load source records from a snapshot file or a live DynamoDB scan."""
    if input_file is not None:
        records = read_export(input_file)
    else:
        source_table = table or create_dynamo_table(
            table_name, endpoint_url=endpoint_url, region_name=region_name
        )
        records = records_from_items(iter_dynamo_scan(source_table))
    if apps:
        allowed = set(apps)
        records = [record for record in records if record.app in allowed]
    return records


def _batched(records: Sequence[Record], batch_size: int) -> Iterator[Sequence[Record]]:
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    for start in range(0, len(records), batch_size):
        yield records[start : start + batch_size]


def summarize_records(records: Iterable[Record]) -> dict[str, Any]:
    """Compute total/per-partition counts and deterministic SHA-256 checksums."""
    ordered = sorted(records, key=lambda record: (record.app, record.id))
    total_hash = hashlib.sha256()
    app_hashers: dict[str, Any] = {}
    app_counts: dict[str, int] = defaultdict(int)

    for record in ordered:
        line = canonical_json(
            {"app": record.app, "id": record.id, "data": record.data}
        ).encode("utf-8") + b"\n"
        total_hash.update(line)
        app_hashers.setdefault(record.app, hashlib.sha256()).update(line)
        app_counts[record.app] += 1

    partitions = {
        app: {"count": app_counts[app], "checksum": app_hashers[app].hexdigest()}
        for app in sorted(app_counts)
    }
    return {
        "count": len(ordered),
        "partition_count": len(partitions),
        "checksum": total_hash.hexdigest(),
        "partitions": partitions,
    }


def write_export(
    path: str | Path,
    records: Sequence[Record],
    *,
    source_table: str = DEFAULT_DYNAMO_TABLE,
) -> dict[str, Any]:
    """Write a gzipped JSONL snapshot plus a manifest for rollback/verification."""
    export_path = Path(path)
    export_path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(records, key=lambda record: (record.app, record.id))
    with gzip.open(export_path, "wt", encoding="utf-8") as handle:
        for record in ordered:
            handle.write(
                canonical_json(
                    {"app": record.app, "id": record.id, "data": record.data}
                )
                + "\n"
            )
    summary = summarize_records(ordered)
    manifest = {
        "format": EXPORT_FORMAT,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_table": source_table,
        "record_count": summary["count"],
        "partition_count": summary["partition_count"],
        "checksum": summary["checksum"],
        "partitions": summary["partitions"],
        "export_file": export_path.name,
        "compressed_size_bytes": export_path.stat().st_size,
    }
    manifest_path = Path(str(export_path) + MANIFEST_SUFFIX)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def read_export(path: str | Path) -> list[Record]:
    """Read a gzipped JSONL snapshot written by :func:`write_export`."""
    records: list[Record] = []
    with gzip.open(Path(path), "rt", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            payload = json.loads(stripped)
            if not isinstance(payload, dict):
                raise ValueError(f"snapshot line {line_number} is not a JSON object")
            raw_app = payload.get("app")
            if raw_app is None or str(raw_app) == "":
                raise ValueError(f"snapshot line {line_number} is missing app")
            raw_id = payload.get("id")
            data = payload.get("data")
            if data is None:
                data = {}
            if not isinstance(data, dict):
                raise ValueError(f"snapshot line {line_number} data must be an object")
            records.append(
                Record(
                    app=str(raw_app),
                    id="" if raw_id is None else str(raw_id),
                    data=normalize_item(data),
                )
            )
    return records


def redact_url(text: str) -> str:
    """Remove database URL credentials from any string before printing it."""
    if not text:
        return text
    cleaned = re.sub(r"(?i)(password\s*=\s*)([^\s]+)", r"\1***", text)
    cleaned = re.sub(
        r"(?i)((?:postgres(?:ql)?(?:\+[a-z0-9_]+)?)://[^:/@\s]+:)([^@\s]+)(@)",
        r"\1***\3",
        cleaned,
    )
    cleaned = re.sub(r"(?i)(://[^:/@\s]+:)([^@\s]+)(@)", r"\1***\3", cleaned)
    return cleaned


def quote_identifier(table: str) -> str:
    """Validate and quote a PostgreSQL table identifier."""
    if not _TABLE_NAME_RE.fullmatch(table or ""):
        raise ValueError(f"invalid PostgreSQL table name: {table!r}")
    return f'"{table}"'


def connect_postgres(database_url: str | None) -> Any:
    """Open a psycopg3 connection to the target PostgreSQL database."""
    if not database_url:
        raise ValueError("database URL is required (--database-url or DATABASE_URL)")
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - depends on runtime image
        raise RuntimeError(
            "psycopg is required for the PostgreSQL migration (pip install 'psycopg[binary]')"
        ) from exc
    return psycopg.connect(database_url)


def ensure_schema(conn: Any, table: str) -> None:
    """Create the COM-26 PostgreSQL KV table if it does not already exist."""
    quoted = quote_identifier(table)
    cursor = conn.cursor()
    try:
        cursor.execute(
            f"CREATE TABLE IF NOT EXISTS {quoted} ("
            "app TEXT NOT NULL, "
            "id TEXT NOT NULL, "
            "data JSONB NOT NULL, "
            "PRIMARY KEY (app, id))"
        )
        conn.commit()
    finally:
        cursor.close()


def apply_records(
    conn: Any, table: str, records: Sequence[Record], *, batch_size: int = BATCH_SIZE
) -> int:
    """Upsert records into the PostgreSQL KV table in deterministic batches."""
    quoted = quote_identifier(table)
    sql = (
        f"INSERT INTO {quoted} (app, id, data) VALUES (%s, %s, %s::jsonb) "
        "ON CONFLICT (app, id) DO UPDATE SET data = EXCLUDED.data"
    )
    written = 0
    cursor = conn.cursor()
    try:
        for batch in _batched(records, batch_size):
            cursor.executemany(
                sql,
                [
                    (record.app, record.id, canonical_json(record.data))
                    for record in batch
                ],
            )
            written += len(batch)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
    return written


def read_postgres_records(
    conn: Any, table: str, *, apps: Sequence[str] | None = None
) -> list[Record]:
    """Read KV records back from PostgreSQL for parity verification."""
    quoted = quote_identifier(table)
    sql = f"SELECT app, id, data FROM {quoted}"
    params: Any = None
    if apps:
        sql += " WHERE app = ANY(%s)"
        params = [list(apps)]
    sql += " ORDER BY app, id"
    cursor = conn.cursor()
    try:
        if params is not None:
            cursor.execute(sql, params)
        else:
            cursor.execute(sql)
        rows = cursor.fetchall()
    finally:
        cursor.close()

    records: list[Record] = []
    for row in rows:
        if isinstance(row, dict):
            raw_app, raw_id, raw_data = row.get("app"), row.get("id"), row.get("data")
        else:
            raw_app, raw_id, raw_data = row[0], row[1], row[2]
        if isinstance(raw_data, (str, bytes, bytearray)):
            raw_data = json.loads(raw_data)
        if raw_data is None:
            raw_data = {}
        if not isinstance(raw_data, dict):
            raise ValueError("PostgreSQL KV data column must contain a JSON object")
        records.append(
            Record(
                app=str(raw_app),
                id="" if raw_id is None else str(raw_id),
                data=normalize_item(raw_data),
            )
        )
    return records


def verify_parity(
    source_records: Sequence[Record],
    target_records: Sequence[Record],
    *,
    expected_count: int | None = None,
) -> dict[str, Any]:
    """Verify row-count and checksum parity between Dynamo snapshot and PostgreSQL."""
    source = summarize_records(source_records)
    target = summarize_records(target_records)
    errors: list[str] = []

    if expected_count is not None and source["count"] != expected_count:
        errors.append(
            f"source count mismatch: expected {expected_count}, source={source['count']}"
        )
    if source["count"] != target["count"]:
        errors.append(
            f"row count mismatch: source={source['count']}, target={target['count']}"
        )

    source_apps = set(source["partitions"])
    target_apps = set(target["partitions"])
    missing = sorted(source_apps - target_apps)
    extra = sorted(target_apps - source_apps)
    if missing:
        errors.append(f"missing partitions in target: {', '.join(missing)}")
    if extra:
        errors.append(f"extra partitions in target: {', '.join(extra)}")

    for app in sorted(source_apps & target_apps):
        source_app = source["partitions"][app]
        target_app = target["partitions"][app]
        if source_app["count"] != target_app["count"]:
            errors.append(
                f"partition {app} count mismatch: "
                f"source={source_app['count']}, target={target_app['count']}"
            )
        if source_app["checksum"] != target_app["checksum"]:
            errors.append(f"partition {app} checksum mismatch")

    if source["checksum"] != target["checksum"]:
        errors.append("overall checksum mismatch")

    report = {
        "matched": not errors,
        "source_count": source["count"],
        "target_count": target["count"],
        "expected_count": expected_count,
        "source_checksum": source["checksum"],
        "target_checksum": target["checksum"],
        "partition_count": source["partition_count"],
        "partitions": source["partitions"],
        "errors": errors,
    }
    if errors:
        raise MigrationVerificationError("; ".join(errors), report=report)
    return report


def rollback_records(
    conn: Any, table: str, records: Sequence[Record], *, batch_size: int = BATCH_SIZE
) -> int:
    """Delete the migrated (app, id) keys from the PostgreSQL KV table."""
    quoted = quote_identifier(table)
    sql = f"DELETE FROM {quoted} WHERE app = %s AND id = %s"
    attempted = 0
    cursor = conn.cursor()
    try:
        for batch in _batched(records, batch_size):
            cursor.executemany(sql, [(record.app, record.id) for record in batch])
            attempted += len(batch)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
    return attempted


def parse_apps(value: str | None) -> list[str] | None:
    """Parse a comma-separated --apps filter into a sorted list of partitions."""
    if not value:
        return None
    apps = sorted({part.strip() for part in value.split(",") if part.strip()})
    return apps or None


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser for the DynamoDB -> PostgreSQL KV migration."""
    parser = argparse.ArgumentParser(
        description="Migrate DynamoDB vimal KV data to the PostgreSQL KV table (default: dry-run)."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="export a snapshot, upsert all records into PostgreSQL and verify parity",
    )
    mode.add_argument(
        "--verify",
        action="store_true",
        help="compare source and PostgreSQL counts/checksums without writing",
    )
    mode.add_argument(
        "--rollback",
        action="store_true",
        help="delete the migrated keys listed in the snapshot from PostgreSQL",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="explicit dry-run (default): report counts/checksum without writing",
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("CLIO_DATABASE_URL") or os.getenv("DATABASE_URL"),
        help="PostgreSQL URL (default: CLIO_DATABASE_URL or DATABASE_URL)",
    )
    parser.add_argument(
        "--pg-table",
        default=os.getenv("CLIO_PG_TABLE") or DEFAULT_PG_TABLE,
        help=f"PostgreSQL KV table name (default: {DEFAULT_PG_TABLE})",
    )
    parser.add_argument(
        "--dynamo-table",
        default=os.getenv("DYNAMO_TABLE") or DEFAULT_DYNAMO_TABLE,
        help=f"DynamoDB source table (default: {DEFAULT_DYNAMO_TABLE})",
    )
    parser.add_argument(
        "--dynamo-endpoint-url",
        default=os.getenv("DYNAMO_ENDPOINT_URL") or None,
        help="optional DynamoDB endpoint URL (tests/local moto)",
    )
    parser.add_argument(
        "--aws-region",
        default=os.getenv("AWS_REGION") or "us-east-1",
        help="AWS region for DynamoDB (default: AWS_REGION or us-east-1)",
    )
    parser.add_argument(
        "--input-file",
        default=None,
        help="read source records from an existing gzipped JSONL snapshot instead of DynamoDB",
    )
    parser.add_argument(
        "--export-file",
        default=None,
        help=f"snapshot path to write/read (apply default: {DEFAULT_EXPORT_FILE})",
    )
    parser.add_argument(
        "--apps",
        default=None,
        help="optional comma-separated app partition filter (default: all partitions)",
    )
    parser.add_argument(
        "--expected-count",
        type=int,
        default=None,
        help="expected source record count (for the one-off migration: 92566)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=BATCH_SIZE,
        help=f"PostgreSQL executemany batch size (default: {BATCH_SIZE})",
    )
    return parser


def _dry_run_report(
    records: Sequence[Record],
    args: argparse.Namespace,
    summary: dict[str, Any],
) -> dict[str, Any]:
    return {
        "mode": "dry-run",
        "source": args.input_file or f"dynamodb:{args.dynamo_table}",
        "pg_table": args.pg_table,
        "source_count": summary["count"],
        "expected_count": args.expected_count,
        "partition_count": summary["partition_count"],
        "checksum": summary["checksum"],
        "partitions": summary["partitions"],
        "export_file": None,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run the COM-27 DynamoDB -> PostgreSQL KV migration CLI."""
    args = build_parser().parse_args(argv)
    try:
        if args.batch_size <= 0:
            raise ValueError("--batch-size must be positive")
        apps = parse_apps(args.apps)
        if args.rollback:
            snapshot = args.input_file or args.export_file or DEFAULT_EXPORT_FILE
            records = read_export(snapshot)
            if apps:
                allowed = set(apps)
                records = [record for record in records if record.app in allowed]
            if not records:
                raise ValueError("rollback snapshot contains no records")
            conn = connect_postgres(args.database_url)
            try:
                deleted = rollback_records(conn, args.pg_table, records, batch_size=args.batch_size)
            finally:
                conn.close()
            report = {
                "mode": "rollback",
                "pg_table": args.pg_table,
                "snapshot": str(snapshot),
                "keys_attempted": deleted,
                "partition_count": summarize_records(records)["partition_count"],
            }
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0

        records = load_source_records(
            table_name=args.dynamo_table,
            endpoint_url=args.dynamo_endpoint_url,
            region_name=args.aws_region,
            input_file=args.input_file,
            apps=apps,
        )
        summary = summarize_records(records)
        if args.expected_count is not None and summary["count"] != args.expected_count:
            raise MigrationVerificationError(
                f"source count mismatch: expected {args.expected_count}, got {summary['count']}"
            )

        if not args.apply and not args.verify:
            report = _dry_run_report(records, args, summary)
            if args.export_file:
                manifest = write_export(
                    args.export_file, records, source_table=args.dynamo_table
                )
                report["export_file"] = args.export_file
                report["manifest"] = manifest
            print(DRY_RUN_LINE)
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0

        conn = connect_postgres(args.database_url)
        try:
            if args.apply:
                export_path = args.export_file or DEFAULT_EXPORT_FILE
                manifest = write_export(
                    export_path, records, source_table=args.dynamo_table
                )
                ensure_schema(conn, args.pg_table)
                written = apply_records(
                    conn, args.pg_table, records, batch_size=args.batch_size
                )
                target_records = read_postgres_records(conn, args.pg_table, apps=apps)
                report = verify_parity(
                    records, target_records, expected_count=args.expected_count
                )
                report.update(
                    {
                        "mode": "apply",
                        "pg_table": args.pg_table,
                        "written": written,
                        "export_file": export_path,
                        "manifest": manifest,
                    }
                )
                print(json.dumps(report, indent=2, sort_keys=True))
                return 0

            target_records = read_postgres_records(conn, args.pg_table, apps=apps)
            report = verify_parity(
                records, target_records, expected_count=args.expected_count
            )
            report.update({"mode": "verify", "pg_table": args.pg_table})
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — CLI prints a redacted error and exits non-zero
        print(f"ERROR: {redact_url(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
