import importlib.util
import json
from pathlib import Path

import pytest
from moto import mock_aws

import config
import db
import dynamo_store as store
from models import COMPACT_ISSUE_FIELDS, compact_issue

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "migrate_to_dynamodb.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_migrate_to_dynamodb", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migrate = _load_script()


@pytest.fixture
def dynamo(monkeypatch):
    for name, value in {
        "dynamo_table": "vimal-test",
        "aws_region": "us-east-1",
        "aws_access_key_id": "testing",
        "aws_secret_access_key": "testing",
        "dynamo_endpoint_url": None,
    }.items():
        monkeypatch.setattr(config.settings, name, value)
    with mock_aws():
        client = store.get_client()
        store.ensure_table(client)
        yield client


@pytest.fixture
def sqlite_db(tmp_path):
    path = str(tmp_path / "mnemosyne.db")
    db.init_db(path)
    conn = db.get_connection(path)
    try:
        conn.execute(
            "INSERT INTO issues (id, title, description, state, priority, parent_id, "
            "url, created_at, created_by, started_at, completed_at, grooming_started_at, "
            "grooming_completed_at, assignee, linear_id, qa_verdict, qa_findings, "
            "qa_evidence, qa_reviewed_at, qa_reviewer, qa_submission_token, "
            "qa_specs_revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "?, ?, ?, ?, ?, ?, ?)",
            (
                "COM-1",
                "Parent epic",
                "Parent description",
                "In Progress",
                1,
                None,
                "https://example.com/COM-1",
                "2026-12-20T01:00:00+00:00",
                "elara",
                "2026-12-20T01:05:00+00:00",
                None,
                None,
                None,
                "vimal",
                "lin-1",
                None,
                "",
                "[]",
                None,
                None,
                "tok-1",
                "rev-1",
            ),
        )
        conn.execute(
            "INSERT INTO issues (id, title, description, state, priority, parent_id, "
            "url, created_at, created_by, qa_verdict, qa_findings, qa_evidence, "
            "qa_reviewed_at, qa_reviewer) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "?, ?)",
            (
                "COM-2",
                "Child story",
                "Child description",
                "Done",
                2,
                "COM-1",
                None,
                "2026-12-20T02:00:00+00:00",
                "apollo",
                "pass",
                "looks good",
                json.dumps(["https://ci.example.com/run/1"]),
                "2026-12-20T03:00:00+00:00",
                "quality-analyst",
            ),
        )
        conn.executemany(
            "INSERT INTO issue_labels (issue_id, label) VALUES (?, ?)",
            [("COM-1", "epic"), ("COM-2", "bug"), ("COM-2", "profile:story")],
        )
        conn.executemany(
            "INSERT INTO issue_comments (id, issue_id, author, body, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (
                    "COM-1#c2026-12-20T01:10:00+00:00",
                    "COM-1",
                    "elara",
                    "first",
                    "2026-12-20T01:10:00+00:00",
                ),
                (
                    "COM-2#c2026-12-20T02:10:00+00:00",
                    "COM-2",
                    "hermes",
                    "second",
                    "2026-12-20T02:10:00+00:00",
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO issue_history (id, issue_id, field, old_value, new_value, "
            "actor, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "COM-1#h1",
                    "COM-1",
                    "created",
                    None,
                    "Parent epic",
                    "elara",
                    "2026-12-20T01:00:00+00:00",
                ),
                (
                    "COM-1#h2",
                    "COM-1",
                    "state",
                    "Backlog",
                    "In Progress",
                    "elara",
                    "2026-12-20T01:05:00+00:00",
                ),
                (
                    "COM-2#h1",
                    "COM-2",
                    "created",
                    None,
                    "Child story",
                    "apollo",
                    "2026-12-20T02:00:00+00:00",
                ),
            ],
        )
        conn.execute("UPDATE seq SET value=? WHERE id='issue-seq'", (2,))
        conn.commit()
    finally:
        conn.close()
    return path


def test_parser_defaults_to_dry_run_and_apply_enables_writes():
    assert migrate.build_parser().parse_args([]).apply is False
    assert migrate.build_parser().parse_args(["--apply"]).apply is True


def test_dry_run_prints_before_counts_and_writes_nothing(sqlite_db, dynamo, capsys):
    result = migrate.run_migration(db_path=sqlite_db)

    assert result["applied"] is False
    output = capsys.readouterr().out
    assert "Mode: DRY-RUN (no writes)" in output
    assert "Dry run — no changes written" in output
    assert "issues" in output and "labels" in output
    assert "comments" in output and "history" in output
    assert "seq (issue-seq)" in output
    for app in (store.ISSUE_APP, store.LABEL_APP, store.COMMENT_APP, store.HISTORY_APP):
        assert migrate._scan_app(dynamo, app) == []


def test_apply_migrates_all_namespaces_and_verifies(sqlite_db, dynamo, capsys):
    result = migrate.run_migration(db_path=sqlite_db, apply=True, client=dynamo)

    assert result["applied"] is True
    assert result["before"] == result["after"]
    assert result["after"][store.ISSUE_APP] == 2
    assert result["after"][store.LABEL_APP] == 3
    assert result["after"][store.COMMENT_APP] == 2
    assert result["after"][store.HISTORY_APP] == 3
    assert result["after"][store.STATE_APP] == 2
    assert result["after"][store.CHILD_APP] == 1
    output = capsys.readouterr().out
    assert "Verification:" in output
    assert "namespace counts: PASS" in output
    assert "field-by-field spot-check: PASS" in output
    assert "counters equal recomputed totals: PASS" in output
    assert "seq equals max identifier: PASS (COM-2)" in output

    child = store.get_issue("COM-2", client=dynamo)
    assert child["title"] == "Child story"
    assert child["state"] == "Done"
    assert child["parent"] == "COM-1"
    assert child["labels"] == ["bug", "profile:story"]
    assert child["updated_at"] == "2026-12-20T02:00:00+00:00"
    qa_fields = {
        "qa_verdict": "pass",
        "qa_findings": "looks good",
        "qa_reviewed_at": "2026-12-20T03:00:00+00:00",
        "qa_reviewer": "quality-analyst",
        "qa_evidence": ["https://ci.example.com/run/1"],
    }
    assert qa_fields.keys() <= set(COMPACT_ISSUE_FIELDS)
    compact = compact_issue(child)
    assert compact == {
        field: child[field] for field in COMPACT_ISSUE_FIELDS if field in child
    }
    assert {field: compact[field] for field in qa_fields} == qa_fields

    assert store.get_counter("total", dynamo) == 2
    assert store.get_counter("state#Done", dynamo) == 1
    assert store.get_counter("label#bug", dynamo) == 1
    assert store.get_counter("history#COM-000001", dynamo) == 1
    assert store.get_counts(dynamo)["states"] == {"In Progress": 1, "Done": 1}
    assert store.list_issue_ids_by_label("bug", dynamo) == ["COM-2"]
    assert store.list_children("COM-1", client=dynamo) == ["COM-2"]
    assert store.list_history("COM-1", client=dynamo)[1]["seq"] == 1
    assert [c["body"] for c in store.list_comments("COM-1", client=dynamo)] == ["first"]
    seq_item = dynamo.get_item(
        TableName="vimal-test",
        Key=store._key(store.SEQ_APP, store.ISSUE_SEQ_ID),
        ConsistentRead=True,
    )["Item"]
    assert int(seq_item["value"]["N"]) == 2


def test_apply_is_idempotent(sqlite_db, dynamo):
    first = migrate.run_migration(db_path=sqlite_db, apply=True, client=dynamo)
    second = migrate.run_migration(db_path=sqlite_db, apply=True, client=dynamo)

    assert first["after"] == second["after"]
    raw_counts = {
        app: len(migrate._scan_app(dynamo, app))
        for app in (
            store.ISSUE_APP,
            store.LABEL_APP,
            store.COMMENT_APP,
            store.HISTORY_APP,
        )
    }
    assert raw_counts == {
        store.ISSUE_APP: 2,
        store.LABEL_APP: 3,
        store.COMMENT_APP: 2,
        store.HISTORY_APP: 3,
    }


@pytest.mark.parametrize(
    ("identifier", "field", "value"),
    [
        ("COM-1", "title", "Tampered"),
        ("COM-2", "qa_verdict", "fail"),
    ],
)
def test_verify_target_rejects_tampered_issue(sqlite_db, dynamo, identifier, field, value):
    migrate.run_migration(db_path=sqlite_db, apply=True, client=dynamo)
    item = dynamo.get_item(
        TableName="vimal-test",
        Key=store._key(store.ISSUE_APP, store.issue_key(identifier)),
        ConsistentRead=True,
    )["Item"]
    item[field] = {"S": value}
    dynamo.put_item(TableName="vimal-test", Item=item)

    with pytest.raises(
        migrate.MigrationVerificationError, match=f"issue {identifier} field mismatch"
    ):
        migrate.verify_target(migrate.read_sqlite(sqlite_db), dynamo)


def test_apply_fails_loudly_on_count_mismatch(sqlite_db, dynamo):
    dynamo.put_item(
        TableName="vimal-test",
        Item={
            "app": {"S": store.ISSUE_APP},
            "id": {"S": "COM-009999"},
            "identifier": {"S": "COM-9999"},
            "title": {"S": "stale"},
            "state": {"S": "Backlog"},
            "labels": {"L": []},
        },
    )

    with pytest.raises(
        migrate.MigrationVerificationError, match="mnemosyne-issue count mismatch"
    ):
        migrate.run_migration(db_path=sqlite_db, apply=True, client=dynamo)


def test_cli_returns_failure_on_verification_error(
    sqlite_db, dynamo, capsys, monkeypatch
):
    monkeypatch.setattr(migrate.store, "get_client", lambda: dynamo)
    dynamo.put_item(
        TableName="vimal-test",
        Item={"app": {"S": store.ISSUE_APP}, "id": {"S": "COM-009999"}},
    )

    assert migrate.main(["--db", sqlite_db, "--apply"]) == 1
    assert "MIGRATION FAILED" in capsys.readouterr().err
