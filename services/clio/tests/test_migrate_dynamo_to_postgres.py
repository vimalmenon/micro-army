"""Tests for COM-27 DynamoDB vimal -> PostgreSQL KV ETL script."""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "migrate_dynamo_to_postgres.py"
)


@pytest.fixture(scope="module")
def migrate() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "migrate_dynamo_to_postgres", SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeTable:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []
        self.page_index = 0

    def scan(self, **kwargs):
        self.calls.append(kwargs)
        page = self.pages[self.page_index]
        self.page_index += 1
        return page


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.result = []

    def execute(self, sql, params=None):
        self.conn.statements.append((sql, params))
        if sql.startswith("CREATE TABLE"):
            self.conn.schema_created = True
        if sql.startswith("SELECT"):
            rows = sorted(self.conn.rows.items())
            if params:
                allowed = set(params[0])
                rows = [(key, value) for key, value in rows if key[0] in allowed]
            self.result = [
                (app, item_id, json.dumps(value)) for (app, item_id), value in rows
            ]
        else:
            self.result = []

    def executemany(self, sql, params):
        params = list(params)
        self.conn.statements.append((sql, params))
        if sql.startswith("DELETE FROM"):
            for app, item_id in params:
                self.conn.rows.pop((app, item_id), None)
            return
        for app, item_id, raw_data in params:
            if sql.startswith("INSERT"):
                self.conn.rows[(app, item_id)] = json.loads(raw_data)

    def fetchall(self):
        return list(self.result)

    def close(self):
        self.conn.closed_cursors += 1


class FakeConnection:
    def __init__(self):
        self.rows = {}
        self.statements = []
        self.commits = 0
        self.rollbacks = 0
        self.close_count = 0
        self.closed_cursors = 0
        self.schema_created = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.close_count += 1


def sample_items():
    return [
        {
            "app": "agent-lessons",
            "id": "oracle",
            "lesson_count": Decimal("4"),
            "ratio": Decimal("0.75"),
            "tags": {"b", "a"},
        },
        {
            "app": "code-analysis",
            "id": "finding-1",
            "severity": "high",
            "nested": {"z": 1, "a": [1, 2]},
        },
        {"app": "story-features", "id": "COM-1", "title": "Feature"},
        {"app": "agent-lessons", "id": "apollo", "lesson_count": Decimal("2")},
    ]


def test_scan_all_dynamo_pages_and_build_records(migrate):
    table = FakeTable(
        [
            {"Items": sample_items()[:2], "LastEvaluatedKey": {"app": "x", "id": "y"}},
            {"Items": sample_items()[2:]},
        ]
    )
    scanned = list(migrate.iter_dynamo_scan(table))
    assert len(scanned) == 4
    assert table.calls[0] == {}
    assert table.calls[1] == {"ExclusiveStartKey": {"app": "x", "id": "y"}}

    records = migrate.records_from_items(scanned)
    assert [(record.app, record.id) for record in records] == [
        ("agent-lessons", "apollo"),
        ("agent-lessons", "oracle"),
        ("code-analysis", "finding-1"),
        ("story-features", "COM-1"),
    ]
    oracle = next(record for record in records if record.id == "oracle")
    assert oracle.data["lesson_count"] == 4
    assert oracle.data["ratio"] == 0.75
    assert oracle.data["tags"] == ["a", "b"]


def test_make_record_validates_app_and_defaults_missing_id(migrate):
    with pytest.raises(ValueError, match="missing the app"):
        migrate.make_record({"id": "1"})
    record = migrate.make_record({"app": "only-app"})
    assert record.id == ""


def test_checksums_are_order_independent_and_cover_partitions(migrate):
    records = migrate.records_from_items(sample_items())
    forward = migrate.summarize_records(records)
    reverse = migrate.summarize_records(list(reversed(records)))
    assert forward == reverse
    assert forward["count"] == 4
    assert forward["partition_count"] == 3
    assert forward["partitions"]["agent-lessons"]["count"] == 2
    assert len(forward["checksum"]) == 64
    assert forward["partitions"]["agent-lessons"]["checksum"] != (
        forward["partitions"]["code-analysis"]["checksum"]
    )


def test_export_snapshot_and_manifest_roundtrip(migrate, tmp_path):
    records = migrate.records_from_items(sample_items())
    export_path = tmp_path / "vimal-export.jsonl.gz"

    manifest = migrate.write_export(
        export_path, records, source_table="vimal"
    )

    assert export_path.exists()
    assert manifest["format"] == "clio-dynamo-vimal-export/v1"
    assert manifest["record_count"] == 4
    assert manifest["partition_count"] == 3
    assert manifest["checksum"] == migrate.summarize_records(records)["checksum"]
    assert manifest["compressed_size_bytes"] > 0
    manifest_path = Path(str(export_path) + ".manifest.json")
    assert json.loads(manifest_path.read_text()) == manifest

    lines = gzip.decompress(export_path.read_bytes()).decode().splitlines()
    assert len(lines) == 4
    reloaded = migrate.read_export(export_path)
    assert migrate.summarize_records(reloaded) == migrate.summarize_records(records)


def test_apply_is_idempotent_batched_upsert_and_read_back(migrate):
    conn = FakeConnection()
    records = migrate.records_from_items(sample_items())

    migrate.ensure_schema(conn, "clio_kv")
    assert conn.schema_created is True
    assert conn.commits == 1
    assert conn.statements[0][0].startswith('CREATE TABLE IF NOT EXISTS "clio_kv"')

    written = migrate.apply_records(conn, "clio_kv", records, batch_size=2)
    assert written == 4
    assert len(conn.statements) == 3  # create + two executemany batches
    assert "ON CONFLICT (app, id) DO UPDATE" in conn.statements[1][0]
    assert len(conn.rows) == 4

    # Re-apply with changed data updates the same keys instead of duplicating.
    updated = replace_data(records[0], {"lesson_count": 5})
    written_again = migrate.apply_records(
        conn, "clio_kv", [updated], batch_size=10
    )
    assert written_again == 1
    assert len(conn.rows) == 4
    assert conn.rows[("agent-lessons", "apollo")]["lesson_count"] == 5

    target = migrate.read_postgres_records(conn, "clio_kv")
    assert len(target) == 4
    subset = migrate.read_postgres_records(conn, "clio_kv", apps=["code-analysis"])
    assert [record.id for record in subset] == ["finding-1"]


def replace_data(record, data):
    return type(record)(app=record.app, id=record.id, data=data)


def test_apply_rolls_back_on_failure(migrate):
    conn = FakeConnection()

    def boom(sql, params):
        raise RuntimeError("connection lost")

    cursor = conn.cursor()
    cursor.executemany = boom
    conn.cursor = lambda: cursor  # type: ignore[assignment]
    records = migrate.records_from_items(sample_items())

    with pytest.raises(RuntimeError, match="connection lost"):
        migrate.apply_records(conn, "clio_kv", records)
    assert conn.rollbacks == 1


def test_verify_parity_passes_and_returns_report(migrate):
    conn = FakeConnection()
    records = migrate.records_from_items(sample_items())
    migrate.apply_records(conn, "clio_kv", records, batch_size=3)
    target = migrate.read_postgres_records(conn, "clio_kv")

    report = migrate.verify_parity(records, target, expected_count=4)
    assert report["matched"] is True
    assert report["source_count"] == report["target_count"] == 4
    assert report["source_checksum"] == report["target_checksum"]
    assert report["partition_count"] == 3
    assert report["errors"] == []


def test_verify_parity_detects_count_and_checksum_mismatches(migrate):
    records = migrate.records_from_items(sample_items())

    with pytest.raises(migrate.MigrationVerificationError) as count_error:
        migrate.verify_parity(records[:-1], records)
    message = str(count_error.value)
    assert "row count mismatch" in message
    assert "extra partitions in target: story-features" in message

    without_apollo = [record for record in records if record.id != "apollo"]
    with pytest.raises(migrate.MigrationVerificationError) as partition_error:
        migrate.verify_parity(without_apollo, records)
    assert "partition agent-lessons count mismatch" in str(partition_error.value)

    tampered = list(records)
    tampered[0] = replace_data(tampered[0], {"lesson_count": 999})
    with pytest.raises(migrate.MigrationVerificationError) as checksum_error:
        migrate.verify_parity(records, tampered)
    assert "checksum mismatch" in str(checksum_error.value)
    assert checksum_error.value.report["matched"] is False

    with pytest.raises(migrate.MigrationVerificationError, match="source count mismatch"):
        migrate.verify_parity(records, records, expected_count=92566)

    extra = records + [migrate.Record(app="new-partition", id="x", data={"k": 1})]
    with pytest.raises(migrate.MigrationVerificationError) as extra_error:
        migrate.verify_parity(records, extra)
    assert "extra partitions in target" in str(extra_error.value)


def test_rollback_deletes_snapshot_keys_only(migrate, tmp_path):
    conn = FakeConnection()
    records = migrate.records_from_items(sample_items())
    migrate.apply_records(conn, "clio_kv", records)
    conn.rows[("unrelated-app", "keep")] = {"keep": True}
    snapshot = tmp_path / "rollback.jsonl.gz"
    migrate.write_export(snapshot, records)

    attempted = migrate.rollback_records(
        conn, "clio_kv", migrate.read_export(snapshot), batch_size=2
    )
    assert attempted == 4
    assert list(conn.rows) == [("unrelated-app", "keep")]


def test_quote_identifier_rejects_injection(migrate):
    assert migrate.quote_identifier("clio_kv") == '"clio_kv"'
    for bad in ["kv; DROP TABLE x", "schema.table", "kv-name", ""]:
        with pytest.raises(ValueError, match="invalid PostgreSQL table name"):
            migrate.quote_identifier(bad)
    conn = FakeConnection()
    with pytest.raises(ValueError):
        migrate.ensure_schema(conn, "bad;table")


def test_redact_url_never_prints_password(migrate):
    secret = "sup3rsecret"
    url = f"postgresql://clio:{secret}@192.168.10.111:5432/clio?sslmode=require"
    redacted = migrate.redact_url(url)
    assert secret not in redacted
    assert redacted.startswith("postgresql://clio:***@192.168.10.111")

    conn = FakeConnection()
    migrate.ensure_schema(conn, "clio_kv")


def test_all_sixty_plus_partitions_are_reported_without_hardcoding(migrate):
    items = [
        {"app": f"partition-{index:02d}", "id": "one"} for index in range(65)
    ]
    records = migrate.records_from_items(items)
    summary = migrate.summarize_records(records)
    assert summary["count"] == 65
    assert summary["partition_count"] == 65
    assert "partition-00" in summary["partitions"]
    assert "partition-64" in summary["partitions"]


def test_main_dry_run_reports_without_writing_and_expected_count_checks(
    migrate, tmp_path, monkeypatch, capsys
):
    records = migrate.records_from_items(sample_items())
    monkeypatch.setattr(migrate, "load_source_records", lambda **kwargs: records)
    export_path = tmp_path / "snapshot.jsonl.gz"

    assert migrate.main(["--expected-count", "4"]) == 0
    output = capsys.readouterr().out
    assert migrate.DRY_RUN_LINE in output
    report = json.loads(output.split("\n", 1)[1])
    assert report["mode"] == "dry-run"
    assert report["source_count"] == 4
    assert report["partition_count"] == 3
    assert report["export_file"] is None

    assert migrate.main(["--export-file", str(export_path)]) == 0
    assert export_path.exists()
    assert Path(str(export_path) + ".manifest.json").exists()

    exit_code = migrate.main(["--expected-count", "92566"])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "source count mismatch" in captured.err


def test_main_apply_and_verify_use_connection_and_report_parity(
    migrate, tmp_path, monkeypatch, capsys
):
    records = migrate.records_from_items(sample_items())
    monkeypatch.setattr(migrate, "load_source_records", lambda **kwargs: records)
    conns = []

    def fake_connect(database_url):
        conn = FakeConnection()
        conns.append((database_url, conn))
        return conn

    monkeypatch.setattr(migrate, "connect_postgres", fake_connect)
    export_path = tmp_path / "apply-snapshot.jsonl.gz"

    code = migrate.main(
        [
            "--apply",
            "--database-url",
            "postgresql://clio:pw@host/clio",
            "--pg-table",
            "clio_kv",
            "--expected-count",
            "4",
            "--batch-size",
            "2",
            "--export-file",
            str(export_path),
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["mode"] == "apply"
    assert report["matched"] is True
    assert report["written"] == 4
    assert report["export_file"] == str(export_path)
    assert export_path.exists()
    assert "pw" not in output
    database_url, conn = conns[0]
    assert database_url.endswith("/clio")
    assert conn.commits >= 2
    assert conn.close_count == 1

    # Independent verify from the snapshot, no Dynamo source call needed.
    monkeypatch.setattr(
        migrate,
        "load_source_records",
        lambda **kwargs: migrate.read_export(kwargs["input_file"]),
    )

    def verify_connect(database_url):
        conn = FakeConnection()
        conn.rows = dict(conns[0][1].rows)
        conns.append((database_url, conn))
        return conn

    monkeypatch.setattr(migrate, "connect_postgres", verify_connect)
    code = migrate.main(
        [
            "--verify",
            "--input-file",
            str(export_path),
            "--database-url",
            "postgresql://clio:pw@host/clio",
            "--pg-table",
            "clio_kv",
            "--expected-count",
            "4",
        ]
    )
    assert code == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["matched"] is True
    assert verified["mode"] == "verify"
    assert verified["source_checksum"] == report["source_checksum"]


def test_main_verify_exits_nonzero_and_redacts_errors(
    migrate, tmp_path, monkeypatch, capsys
):
    records = migrate.records_from_items(sample_items())
    monkeypatch.setattr(migrate, "load_source_records", lambda **kwargs: records)

    class EmptyConn(FakeConnection):
        pass

    monkeypatch.setattr(migrate, "connect_postgres", lambda url: EmptyConn())
    code = migrate.main(
        [
            "--verify",
            "--database-url",
            "postgresql://clio:secretpw@host/clio",
            "--pg-table",
            "clio_kv",
        ]
    )
    assert code == 1
    captured = capsys.readouterr()
    assert "row count mismatch" in captured.err
    assert "secretpw" not in captured.err


def test_main_rollback_deletes_snapshot_records(migrate, tmp_path, monkeypatch, capsys):
    records = migrate.records_from_items(sample_items())
    snapshot = tmp_path / "rollback.jsonl.gz"
    migrate.write_export(snapshot, records)
    conn = FakeConnection()
    migrate.apply_records(conn, "clio_kv", records)
    monkeypatch.setattr(migrate, "connect_postgres", lambda url: conn)

    code = migrate.main(
        [
            "--rollback",
            "--input-file",
            str(snapshot),
            "--database-url",
            "postgresql://clio:pw@host/clio",
            "--pg-table",
            "clio_kv",
            "--batch-size",
            "2",
        ]
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "rollback"
    assert report["keys_attempted"] == 4
    assert conn.rows == {}
    assert conn.close_count == 1


def test_parser_defaults_are_dry_run_and_configurable(migrate):
    args = migrate.build_parser().parse_args([])
    assert args.apply is False
    assert args.verify is False
    assert args.rollback is False
    assert args.pg_table == "clio_kv"
    assert args.dynamo_table == "vimal"
    assert args.batch_size == 500
    assert args.expected_count is None
    with pytest.raises(SystemExit):
        migrate.build_parser().parse_args(["--apply", "--verify"])


def test_partial_wiki_backfill_only_writes_wiki_partition(
    migrate, tmp_path, monkeypatch, capsys
):
    """COM-50: --apps wiki backfills only wiki and preserves existing partitions."""
    items = [
        {
            "app": "wiki",
            "id": "ai-team",
            "title": "AI Team",
            "content": "# AI Team",
            "tags": ["ai", "agents"],
            "files": [],
            "author": "elara",
            "created_at": "2026-12-07T23:58:56Z",
            "updated_at": "2026-12-08T01:02:03+00:00",
        },
        {
            "app": "wiki",
            "id": "admin",
            "title": "Admin",
            "content": "# Admin",
            "tags": ["admin"],
            "files": [],
            "author": "elara",
            "created_at": "2026-12-07T23:58:56Z",
            "updated_at": "2026-12-07T23:58:56Z",
        },
        {"app": "agents", "id": "oracle", "title": "Should not be migrated"},
    ]
    all_records = migrate.records_from_items(items)

    def load_source_records(*, apps=None, **kwargs):
        if not apps:
            return all_records
        allowed = set(apps)
        return [record for record in all_records if record.app in allowed]

    conn = FakeConnection()
    migrate.apply_records(
        conn,
        "vimal",
        [migrate.Record(app="agents", id="oracle", data={"agent_id": "oracle"})],
    )
    monkeypatch.setattr(migrate, "load_source_records", load_source_records)
    monkeypatch.setattr(migrate, "connect_postgres", lambda url: conn)

    code = migrate.main(
        [
            "--apply",
            "--database-url",
            "postgresql://clio:***@host/clio",
            "--pg-table",
            "vimal",
            "--apps",
            "wiki",
            "--expected-count",
            "2",
            "--export-file",
            str(tmp_path / "wiki-export.jsonl.gz"),
        ]
    )

    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "apply"
    assert report["matched"] is True
    assert report["written"] == 2
    assert report["source_count"] == report["target_count"] == 2
    assert report["partition_count"] == 1
    assert set(conn.rows) == {
        ("agents", "oracle"),
        ("wiki", "admin"),
        ("wiki", "ai-team"),
    }
    assert conn.rows[("agents", "oracle")] == {"agent_id": "oracle"}
    assert conn.rows[("wiki", "ai-team")]["title"] == "AI Team"
