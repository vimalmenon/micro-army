import ast
import asyncio
import hashlib
import json
import sqlite3
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import Mock, call, sentinel

import db
import main
import pg_service as pg
import pg_store
import pytest
import service
from fastapi import HTTPException
from models import COMPACT_ISSUE_FIELDS, ImportIssue

ISSUE = "COM-8"
PARENT = "COM-2"
NOW = "2026-01-01T00:00:00+00:00"
URL = "https://example.com/test"


@pytest.mark.parametrize(
    "name,args,kwargs",
    [
        ("list_issues", ("Todo", 2, 1, "3", "bug"), {"compact": True}),
        ("create_issue", ("Title", "Body", 1, PARENT, "bot", ["bug"]), {}),
        ("import_issues", ([{"identifier": ISSUE}],), {}),
        ("get_issue", (ISSUE,), {}),
        (
            "update_issue",
            (ISSUE, "title", "body"),
            {
                "parent": PARENT,
                "priority": None,
                "acceptance_criteria": None,
                "test_notes": None,
                "ux_reviews": None,
                "invalidate_qa": True,
                "qa_specs_revision": "new",
                "expected_qa_specs_revision": "old",
                "caller": "bot",
                "source": "test",
            },
        ),
        ("update_state", (ISSUE, "Todo", "bot", "Backlog", "revision"), {}),
        (
            "record_qa_review",
            (ISSUE, "pass", "", [URL], "bot"),
            {"submission_token": "token"},
        ),
        ("update_priority", (ISSUE, 4, "bot"), {}),
        ("delete_issue", (ISSUE,), {}),
        ("find_user_by_email", ("user@example.com",), {}),
        ("update_assignee", (ISSUE, "user@example.com", "bot"), {}),
        ("get_activity", (ISSUE,), {}),
        ("add_comment", (ISSUE, "note", "bot"), {}),
        ("add_label", (ISSUE, "bug", "bot"), {}),
        ("remove_label", (ISSUE, "bug", "bot"), {}),
    ],
)
def test_postgres_dispatch(monkeypatch, name, args, kwargs):
    monkeypatch.setattr(service.settings, "store_backend", "postgres")
    sqlite_call = Mock(side_effect=AssertionError("SQLite used in postgres mode"))
    monkeypatch.setattr(service, "get_connection", sqlite_call)
    monkeypatch.setattr(db, "get_connection", sqlite_call)
    backend = Mock(return_value=sentinel.response)
    monkeypatch.setattr(pg, name, backend)
    assert getattr(service, name)(*args, **kwargs) is sentinel.response
    backend.assert_called_once_with(*args, **kwargs)
    sqlite_call.assert_not_called()


@pytest.mark.parametrize("backend", ["sqlite", "dynamo", "postgres"])
def test_backend_flags(monkeypatch, backend):
    monkeypatch.setattr(service.settings, "store_backend", backend)
    assert service._use_postgres() is (backend == "postgres")
    assert service._use_dynamo() is (backend == "dynamo")


class ScriptedConnection:
    def __init__(self, steps):
        self.steps = deque(steps)
        self.commit = Mock()
        self.rollback = Mock()

    def execute(self, sql, params=()):
        sql = " ".join(sql.split())
        assert sql.count("%s") == len(params), sql
        assert self.steps, f"unexpected SQL: {sql}"
        fragment, expected, *result = self.steps.popleft()
        assert fragment in sql, sql
        assert tuple(params) == expected
        value = result[0] if result else []
        if isinstance(value, Exception):
            raise value
        if isinstance(value, int):
            return Mock(rowcount=value)
        return Mock(
            fetchone=Mock(return_value=value[0] if value else None),
            fetchall=Mock(return_value=value),
        )


@pytest.fixture
def script(monkeypatch):
    pending = deque()
    connections = []

    def add(*steps):
        conn = ScriptedConnection(steps)
        pending.append(conn)
        connections.append(conn)
        return conn

    @contextmanager
    def connection():
        assert pending, "unexpected Postgres connection"
        conn = pending.popleft()
        try:
            yield conn
        except Exception:
            conn.rollback()
            raise

    monkeypatch.setattr(pg_store, "get_connection", connection)
    monkeypatch.setattr(pg, "_iso_now", lambda: NOW)
    yield add
    assert not pending
    assert not [step for conn in connections for step in conn.steps]


def issue_row(**fields):
    return {
        **dict.fromkeys(pg.ISSUE_COLUMNS),
        "id": ISSUE,
        "state": "Backlog",
        "title": "Story",
        "description": "## Acceptance criteria\n- Works",
        "created_by": "reporter",
        "qa_evidence": "[]",
        "qa_findings": "",
        **fields,
    }


def lock_issue(**fields):
    return ("FROM issues WHERE id=%s FOR UPDATE", (ISSUE,), [issue_row(**fields)])


def history(field, old, new, actor="elara", identifier=ISSUE):
    return (
        (
            "old_value IS NOT DISTINCT FROM %s AND new_value IS NOT DISTINCT FROM %s",
            (identifier, field, old, new),
        ),
        (
            "INSERT INTO issue_history",
            (f"{identifier}#{NOW}#{field}", identifier, field, old, new, actor, NOW),
        ),
    )


def seq_lock(value):
    return (
        "FROM seq WHERE id='issue-seq' FOR UPDATE",
        (),
        [{"value": value}] if value is not None else [],
    )


@pytest.mark.parametrize("compact", [False, True])
def test_list_issues_filters_paging_and_projection(script, compact):
    row = issue_row(qa_evidence=json.dumps([URL]), started_at=NOW, completed_at=NOW)
    explicit_offset = 9 if compact else 0
    offset = explicit_offset or 2
    
    steps = [
        (
            "SELECT COUNT(*) AS count FROM issues WHERE state = %s AND EXISTS "
            "(SELECT 1 FROM issue_labels WHERE issue_id=issues.id AND label=%s)",
            ("Backlog", "bug"),
            [{"count": 10}],
        ),
        (
            f"SELECT {', '.join(pg.ISSUE_COLUMNS)} FROM issues",
            ("Backlog", "bug", 1, offset),
            [tuple(row[column] for column in pg.ISSUE_COLUMNS)],
        ),
        (
            "WHERE issue_id IN (%s) ORDER BY label",
            (ISSUE,),
            [(ISSUE, "bug"), (ISSUE, "work")],
        ),
    ]
    # Only expect children query if not compact
    if not compact:
        steps.append(
            (
                "SELECT id FROM issues WHERE parent_id=%s AND id<>%s ORDER BY id",
                (ISSUE, ISSUE),
                [],
            ),
        )
    script(*steps)
    page = pg.list_issues("Backlog", 1, explicit_offset, "2", "bug", compact=compact)
    full = service.build_issue_dict(None, row, ["bug", "work"])
    assert full["qa_evidence"] == [URL]
    assert full["acceptance_criteria"] == "- Works"
    assert full["picked_at"] == full["finished_at"] == NOW
    projected = {key: full[key] for key in COMPACT_ISSUE_FIELDS if key in full}
    assert page == {
        "items": [projected if compact else full],
        "total": 10,
        "next_cursor": None if compact else "3",
    }
    assert ("description" in page["items"][0]) is not compact


@pytest.mark.parametrize("cursor", ["", "-1", "1.5", "１", str(2**63)])
def test_invalid_cursor(script, cursor):
    with pytest.raises(ValueError, match="^invalid cursor$"):
        pg.list_issues(cursor=cursor)


def test_empty_page(script):
    script(
        ("SELECT COUNT(*) AS count FROM issues", ()),
        ("ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s", (50, 0)),
    )
    assert pg.list_issues() == {"items": [], "total": 0, "next_cursor": None}


@pytest.mark.parametrize("evidence", ["not json", "[2]", "null", "[]"])
def test_get_issue_dict_row_and_missing(script, evidence):
    row = issue_row(assignee="", url="", parent_id="", qa_evidence=evidence)
    script(
        ("FROM issues WHERE id=%s", (ISSUE,), [row]),
        ("ORDER BY label", (ISSUE,), [{"label": "bug"}]),
        (
            "SELECT id FROM issues WHERE parent_id=%s AND id<>%s ORDER BY id",
            (ISSUE, ISSUE),
            [],
        ),
    )
    assert pg.get_issue(ISSUE) == service.build_issue_dict(None, row, ["bug"])
    script(("FROM issues WHERE id=%s", (ISSUE,)))
    assert pg.get_issue(ISSUE) is None


def test_create_issue_and_self_parent_rollback(script):
    advance = ("UPDATE seq SET value=%s", (8,))
    conn = script(
        seq_lock(7),
        advance,
        (
            "VALUES (%s, %s, %s, 'Backlog', %s, %s, NULL, %s, %s)",
            (ISSUE, "Title", "Body", 2, PARENT, NOW, "bot"),
        ),
        (
            "INSERT INTO issue_history",
            (f"{ISSUE}#{NOW}#created", ISSUE, "created", None, "Title", "bot", NOW),
        ),
        ("ON CONFLICT (issue_id, label) DO NOTHING", (ISSUE, "bug")),
        ("ON CONFLICT (issue_id, label) DO NOTHING", (ISSUE, "work")),
    )
    assert pg.create_issue(
        "Title", "Body", 2, PARENT, "bot", ["work", "bug", "bug"]
    ) == {
        "identifier": ISSUE,
        "url": None,
        "created_by": "bot",
    }
    conn.commit.assert_called_once()
    conn = script(seq_lock(None), ("UPDATE seq SET value=%s", (1,)))
    with pytest.raises(ValueError, match="issue cannot be its own parent"):
        pg.create_issue("Title", parent_id="COM-1")
    conn.commit.assert_not_called()
    conn.rollback.assert_called_once()


def test_add_comment_collision(script):
    first = f"{ISSUE}#c{NOW}"
    second = f"{ISSUE}#c2026-01-01T00:00:00.000001+00:00"
    conn = script(
        lock_issue(),
        ("FROM issue_comments WHERE id=%s", (first,), [(first,)]),
        ("FROM issue_comments WHERE id=%s", (second,)),
        ("INSERT INTO issue_comments", (second, ISSUE, "bot", "note", NOW)),
    )
    assert pg.add_comment(ISSUE, "note", "bot") == {
        "id": second,
        "issue_id": ISSUE,
        "author": "bot",
        "body": "note",
        "created_at": NOW,
    }
    conn.commit.assert_called_once()


@pytest.mark.parametrize("add", [True, False])
@pytest.mark.parametrize("changed", [True, False])
def test_label_history_only_when_changed(script, add, changed):
    sql = (
        "ON CONFLICT (issue_id, label) DO NOTHING"
        if add
        else "DELETE FROM issue_labels"
    )
    old, new = (None, "bug") if add else ("bug", None)
    conn = script(
        lock_issue(),
        (sql, (ISSUE, "bug"), int(changed)),
        *(history("label", old, new, "bot") if changed else ()),
    )
    operation = pg.add_label if add else pg.remove_label
    assert operation(ISSUE, "bug", "bot") is None
    conn.commit.assert_called_once()


def test_priority_validates_and_deduplicates_history(script):
    with pytest.raises(ValueError, match="priority must be between 0 and 4"):
        pg.update_priority(ISSUE, 5)
    update = ("UPDATE issues SET priority=%s", (2, ISSUE))
    script(lock_issue(priority=1), update, *history("priority", "1", "2"))
    assert pg.update_priority(ISSUE, 2) == {"identifier": ISSUE, "priority": 2}
    script(
        lock_issue(priority=1),
        update,
        ("new_value IS NOT DISTINCT FROM %s", (ISSUE, "priority", "1", "2"), [(1,)]),
    )
    pg.update_priority(ISSUE, 2)
    script(lock_issue(priority=2), update)
    pg.update_priority(ISSUE, 2)


def test_user_lookup_and_assignment(script):
    select = (
        "WHERE lower(email)=lower(%s)",
        ("USER@example.com",),
        [("u1", "Dev", "user@example.com")],
    )
    script(select)
    assert pg.find_user_by_email("USER@example.com") == {
        "id": "u1",
        "name": "Dev",
        "email": "user@example.com",
    }
    script(select[:2])
    assert pg.find_user_by_email("USER@example.com") is None
    script(select[:2])
    with pytest.raises(ValueError, match="user USER@example.com not found"):
        pg.update_assignee(ISSUE, "USER@example.com")
    conn = script(
        select,
        lock_issue(assignee="Old"),
        ("SET assignee=%s", ("Dev", ISSUE)),
        *history("assignee", "Old", "Dev", "bot"),
    )
    assert pg.update_assignee(ISSUE, "USER@example.com", "bot") == {
        "identifier": ISSUE,
        "assignee": "Dev",
    }
    conn.commit.assert_called_once()


@pytest.mark.parametrize("rowcount", [0, 1])
def test_delete_issue(script, rowcount):
    conn = script(("DELETE FROM issues WHERE id=%s", (ISSUE,), rowcount))
    assert pg.delete_issue(ISSUE) == {"identifier": ISSUE, "deleted": bool(rowcount)}
    conn.commit.assert_called_once()


def test_activity_revision_uses_id_order_and_payload_uses_time_order(script):
    comments = [
        {
            "id": "a",
            "issue_id": ISSUE,
            "author": "dev",
            "body": "late",
            "created_at": NOW,
        },
        {
            "id": "b",
            "issue_id": ISSUE,
            "author": "dev",
            "body": "early",
            "created_at": "2025-01-01",
        },
    ]
    entries = [
        {
            "id": identifier,
            "issue_id": ISSUE,
            "field": "priority",
            "old_value": None,
            "new_value": "1",
            "actor": "dev",
            "at": timestamp,
        }
        for identifier, timestamp in [("a", "invalid"), ("b", NOW)]
    ]
    comment_rows = [tuple(item.values()) for item in comments]
    script(
        ("FROM issues WHERE id=%s", (ISSUE,), [issue_row(state="Todo")]),
        ("FROM issue_comments WHERE issue_id=%s ORDER BY id", (ISSUE,), comment_rows),
        ("FROM issue_history WHERE issue_id=%s ORDER BY id", (ISSUE,), entries),
    )
    canonical = {"state": "Todo", "comments": comments, "history": entries}
    revision = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert pg.get_activity(ISSUE) == {
        "state": "Todo",
        "comments": comments[::-1],
        "history": entries[::-1],
        "revision": revision,
    }


def test_update_issue_noops_and_missing(script):
    assert pg.update_issue(ISSUE) == {"identifier": ISSUE}
    script(lock_issue(state="Done", qa_verdict="pass"))
    assert pg.update_issue(ISSUE, qa_specs_revision="pending:abc") == {
        "identifier": ISSUE,
        "title": "Story",
    }
    script(lock_issue(qa_specs_revision="abc"))
    assert pg.update_issue(ISSUE, qa_specs_revision=" abc ") == {
        "identifier": ISSUE,
        "title": "Story",
    }
    script(("WHERE id=%s FOR UPDATE", (ISSUE,)))
    with pytest.raises(ValueError, match=f"issue {ISSUE} not found"):
        pg.update_issue(ISSUE, title="New")


def test_update_issue_parent_checks(script):
    script(lock_issue())
    with pytest.raises(ValueError, match="issue cannot be its own parent"):
        pg.update_issue(ISSUE, parent=f" {ISSUE} ")
    script(lock_issue(), ("SELECT 1 FROM issues WHERE id=%s", (PARENT,)))
    with pytest.raises(ValueError, match=f"parent issue {PARENT} not found"):
        pg.update_issue(ISSUE, parent=PARENT)


def test_update_issue_edits_and_invalidates_review(script):
    row = issue_row()
    conn = script(
        lock_issue(state="In Review"),
        ("SELECT 1 FROM issues WHERE id=%s", (PARENT,), [(1,)]),
        (
            "SET title=%s, description=%s, parent_id=%s, priority=%s, acceptance_criteria=%s, test_notes=%s, ux_reviews=%s",
            ("New", "Revised", PARENT, row.get("priority"), row.get("acceptance_criteria", ""), row.get("test_notes", ""), row.get("ux_reviews"), ISSUE),
        ),
        *history("title", row["title"], "New"),
        *history("description", row["description"], "Revised"),
        *history("parent", None, PARENT),
        ("qa_submission_token=%s", (None, ISSUE)),
        ("SET state='In Progress', completed_at=NULL", (ISSUE,)),
        *history("state", "In Review", "In Progress"),
    )
    assert pg.update_issue(ISSUE, "New", "Revised", parent=f" {PARENT} ") == {
        "identifier": ISSUE,
        "title": "New",
    }
    conn.commit.assert_called_once()


def test_update_issue_specs_publication(script):
    row = issue_row()
    unchanged = (
        "SET title=%s, description=%s, parent_id=%s, priority=%s, acceptance_criteria=%s, test_notes=%s, ux_reviews=%s",
        ("Story", row["description"], None, row.get("priority"), row.get("acceptance_criteria", ""), row.get("test_notes", ""), row.get("ux_reviews"), ISSUE),
    )
    script(
        lock_issue(state="Done", qa_verdict="pass", qa_specs_revision="old"),
        ("SET qa_specs_revision=%s", ("pending:abc", ISSUE)),
        unchanged,
        ("qa_submission_token=%s", (None, ISSUE)),
        ("SET state='In Progress', completed_at=NULL", (ISSUE,)),
        *history("state", "Done", "In Progress"),
    )
    pg.update_issue(
        ISSUE,
        qa_specs_revision="pending:abc",
        expected_qa_specs_revision="old",
        invalidate_qa=True,
        caller="bot",
        source="test",
    )
    script(lock_issue(qa_specs_revision="pending:abc"))
    with pytest.raises(ValueError, match="story specs publication changed"):
        pg.update_issue(
            ISSUE, qa_specs_revision="abc", expected_qa_specs_revision="stale"
        )
    script(
        lock_issue(qa_specs_revision="pending:abc"),
        ("SET qa_specs_revision=%s", ("abc", ISSUE)),
        unchanged,
    )
    pg.update_issue(
        ISSUE, qa_specs_revision="abc", expected_qa_specs_revision="pending:abc"
    )


@pytest.mark.parametrize(
    "fields,target,kwargs,error",
    [
        ({}, "Done", {}, "story must be In Review with QA sign-off before Done"),
        (
            {"state": "In Review"},
            "Done",
            {},
            r"QA sign-off \(pass\) is required before Done",
        ),
        (
            {"qa_specs_revision": "pending:abc"},
            "In Review",
            {},
            "story specs publication in progress",
        ),
        (
            {},
            "Todo",
            {"expected_state": "Grooming"},
            "is in state 'Backlog', expected 'Grooming'",
        ),
        ({"parent_id": ISSUE}, "Todo", {}, "issue cannot be its own parent"),
    ],
)
def test_update_state_gates(script, fields, target, kwargs, error):
    conn = script(lock_issue(**fields))
    exc_type = service.StateConflictError if "expected_state" in kwargs else ValueError
    with pytest.raises(exc_type, match=error):
        pg.update_state(ISSUE, target, **kwargs)
    conn.commit.assert_not_called()


def test_update_state_revision_and_noop(script):
    with pytest.raises(HTTPException) as exc:
        pg.update_state(ISSUE, "bad")
    assert (exc.value.status_code, exc.value.detail) == (400, "invalid state 'bad'")
    reads = (("FROM issue_comments", (ISSUE,)), ("FROM issue_history", (ISSUE,)))
    script(lock_issue(), *reads)
    with pytest.raises(service.StateConflictError, match="activity revision changed"):
        pg.update_state(ISSUE, "Todo", expected_revision="stale")
    script(lock_issue(), *reads)
    revision = hashlib.sha256(
        b'{"comments":[],"history":[],"state":"Backlog"}'
    ).hexdigest()
    assert pg.update_state(ISSUE, "Backlog", expected_revision=revision) == {
        "identifier": ISSUE,
        "state": "Backlog",
    }


def test_update_state_grooming_and_active_parent_propagation(script, monkeypatch):
    script(
        lock_issue(),
        ("SET state=%s, started_at=%s", ("Grooming", None, None, NOW, None, ISSUE)),
        *history("state", "Backlog", "Grooming"),
    )
    pg.update_state(ISSUE, "Grooming")
    monkeypatch.setattr(pg, "uuid4", Mock(return_value=Mock(hex="token")))
    child = script(
        lock_issue(
            state="Grooming", parent_id=PARENT, grooming_started_at="2025-01-01"
        ),
        (
            "SET state=%s, started_at=%s",
            ("In Review", NOW, None, "2025-01-01", NOW, ISSUE),
        ),
        ("qa_submission_token=%s", ("token", ISSUE)),
        *history("state", "Grooming", "In Review", "bot"),
    )
    parent = script(("AND started_at IS NULL", (NOW, PARENT), 1))
    assert pg.update_state(ISSUE, "In Review", "bot") == {
        "identifier": ISSUE,
        "state": "In Review",
    }
    child.commit.assert_called_once()
    parent.commit.assert_called_once()


def test_terminal_update_derives_start_and_rolls_up_ancestors(script):
    earliest = "2025-01-01"
    child = script(
        lock_issue(parent_id=PARENT),
        (
            "WHERE parent_id=%s AND id<>%s",
            (ISSUE, ISSUE),
            [
                ("COM-22", "Done", f" {earliest} "),
                ("COM-23", "Done", NOW),
                ("COM-24", "Done", None),
            ],
        ),
        ("SET state=%s, started_at=%s", ("Canceled", earliest, NOW, None, None, ISSUE)),
        *history("state", "Backlog", "Canceled"),
    )
    grandparent = "COM-1"
    parent = script(
        (
            "WHERE id=%s FOR UPDATE",
            (PARENT,),
            [issue_row(id=PARENT, state="Grooming", parent_id=grandparent)],
        ),
        (
            "WHERE parent_id=%s AND id<>%s",
            (PARENT, PARENT),
            [(ISSUE, "Canceled", earliest)],
        ),
        (
            "SET state='Done', completed_at=%s, grooming_completed_at=%s",
            (NOW, NOW, PARENT),
        ),
        *history("state", "Grooming", "Done", "epic-rollup", PARENT),
        (
            "WHERE id=%s FOR UPDATE",
            (grandparent,),
            [issue_row(id=grandparent, state="Todo")],
        ),
        (
            "WHERE parent_id=%s AND id<>%s",
            (grandparent, grandparent),
            [(PARENT, "Done", None)],
        ),
        (
            "SET state='Done', completed_at=%s, grooming_completed_at=%s",
            (NOW, None, grandparent),
        ),
        *history("state", "Todo", "Done", "epic-rollup", grandparent),
    )
    assert pg.update_state(ISSUE, "Canceled") == {
        "identifier": ISSUE,
        "state": "Canceled",
    }
    child.commit.assert_called_once()
    parent.commit.assert_called_once()
    script(
        lock_issue(state="Done", completed_at=NOW),
        ("SET state=%s, started_at=%s", ("Todo", None, None, None, None, ISSUE)),
        ("qa_submission_token=%s", (None, ISSUE)),
        *history("state", "Done", "Todo"),
    )
    pg.update_state(ISSUE, "Todo")


@pytest.mark.parametrize(
    "target,followup,message",
    [
        (
            "In Progress",
            ("AND started_at IS NULL", (NOW, PARENT)),
            "propagation failed",
        ),
        ("Canceled", ("WHERE id=%s FOR UPDATE", (PARENT,)), "rollup failed"),
    ],
)
def test_state_followup_failure_does_not_undo_commit(
    script, caplog, target, followup, message
):
    completed = NOW if target == "Canceled" else None
    conn = script(
        lock_issue(parent_id=PARENT, started_at=NOW),
        ("SET state=%s, started_at=%s", (target, NOW, completed, None, None, ISSUE)),
        *history("state", "Backlog", target),
    )
    failed = script((*followup, RuntimeError("store unavailable")))
    assert pg.update_state(ISSUE, target)["state"] == target
    conn.commit.assert_called_once()
    failed.rollback.assert_called_once()
    assert message in caplog.text


@pytest.mark.parametrize("verdict,state", [("pass", "Done"), ("fail", "In Progress")])
def test_qa_reviews_and_retries(script, verdict, state):
    parent_id = PARENT if verdict == "pass" else None
    conn = script(
        lock_issue(state="In Review", qa_submission_token="token", parent_id=parent_id),
        (
            "started_at=COALESCE(started_at, %s)",
            (
                verdict,
                "note",
                json.dumps([URL]),
                NOW,
                "bot",
                state,
                NOW,
                NOW if verdict == "pass" else None,
                ISSUE,
            ),
        ),
        *history("state", "In Review", state, "bot"),
        *history("qa_verdict", None, verdict, "bot"),
    )
    if parent_id:
        script(("WHERE id=%s FOR UPDATE", (parent_id,), [issue_row(state="Done")]))
    result = pg.record_qa_review(
        ISSUE,
        f" {verdict.upper()} ",
        " note ",
        f" , {URL}\n",
        " bot ",
        submission_token="token",
    )
    assert result == {
        "identifier": ISSUE,
        "state": state,
        "verdict": verdict,
        "findings": "note",
        "evidence": [URL],
        "reviewed_at": NOW,
        "reviewer": "bot",
    }
    conn.commit.assert_called_once()
    stored = lock_issue(
        state=state,
        qa_verdict=verdict,
        qa_submission_token="token",
        qa_findings="note",
        qa_evidence=json.dumps([URL]),
        qa_reviewed_at=NOW,
        qa_reviewer="bot",
    )
    script(stored)
    assert (
        pg.record_qa_review(
            ISSUE, verdict, "note", (URL,), "bot", submission_token="token"
        )
        == result
    )
    script(stored)
    with pytest.raises(ValueError, match="a different QA review already exists"):
        pg.record_qa_review(
            ISSUE, verdict, "different", [URL], "bot", submission_token="token"
        )


@pytest.mark.parametrize(
    "fields,verdict,token,evidence,message",
    [
        ({}, "bad", "token", [], "verdict must be 'pass' or 'fail'"),
        ({}, "pass", "stale", [], "QA submission has changed"),
        ({}, "pass", "token", [1], r"QA evidence must be absolute http\(s\) URLs"),
        (
            {},
            "pass",
            "token",
            ["ftp://example.com"],
            r"QA evidence must be absolute http\(s\) URLs",
        ),
        ({}, "pass", "token", None, "evidence is required for QA pass"),
        ({}, "fail", "token", None, "findings are required for QA fail"),
        (
            {"qa_specs_revision": "pending:x"},
            "pass",
            "token",
            [URL],
            "story specs publication in progress",
        ),
        ({"state": "Todo"}, "pass", "token", [URL], "issue must be In Review"),
    ],
)
def test_qa_review_errors(script, fields, verdict, token, evidence, message):
    if verdict != "bad":
        script(
            lock_issue(
                **{"state": "In Review", "qa_submission_token": "token", **fields}
            )
        )
    with pytest.raises(ValueError, match=message):
        pg.record_qa_review(ISSUE, verdict, evidence=evidence, submission_token=token)


def test_import_issues_upserts_and_advances_sequence(script):
    new = ImportIssue(
        identifier="COM-20", title="Imported", state=" done ", created_by="operator"
    ).model_dump()
    edit = ImportIssue(
        identifier=ISSUE,
        title="Edited",
        state=" in review ",
        description="Updated",
        labels=["work", "bug", "work"],
        comments=[{"body": "First"}, {"author": "bot"}],
    ).model_dump()
    conn = script(
        ("WHERE id=%s FOR UPDATE", ("COM-20",)),
        (
            "created_by=COALESCE(NULLIF(%s, ''), issues.created_by)",
            (
                "COM-20",
                "Imported",
                "",
                "Done",
                None,
                None,
                None,
                None,
                "operator",
                None,
                None,
                None,
                None,
                "operator",
            ),
        ),
        ("DELETE FROM issue_labels", ("COM-20",)),
        ("DELETE FROM issue_comments", ("COM-20",)),
        lock_issue(state="In Review"),
        (
            "ON CONFLICT (id) DO UPDATE SET",
            (
                ISSUE,
                "Edited",
                "Updated",
                "In Progress",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
            ),
        ),
        ("qa_submission_token=%s", (None, ISSUE)),
        ("DELETE FROM issue_labels", (ISSUE,)),
        ("INSERT INTO issue_labels", (ISSUE, "bug")),
        ("INSERT INTO issue_labels", (ISSUE, "work")),
        ("DELETE FROM issue_comments", (ISSUE,)),
        ("INSERT INTO issue_comments", (f"{ISSUE}#0", ISSUE, None, "First", None)),
        ("INSERT INTO issue_comments", (f"{ISSUE}#1", ISSUE, "bot", "", None)),
        *history("state", "In Review", " in review ", "import"),
        ("UPDATE seq SET value=GREATEST(value, %s)", (20,)),
    )
    assert pg.import_issues([new, edit]) == {"imported": 1, "updated": 1, "total": 2}
    conn.commit.assert_called_once()


def test_import_rejects_unapproved_done_and_rolls_back(script):
    conn = script(lock_issue())
    with pytest.raises(ValueError, match="story must be In Review with QA sign-off"):
        pg.import_issues(
            [ImportIssue(identifier=ISSUE, title="Done", state="Done").model_dump()]
        )
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()


@pytest.fixture
def postgres_main(monkeypatch):
    monkeypatch.setattr(main.settings, "store_backend", "postgres")
    for name in ("init_db", "get_connection"):
        monkeypatch.setattr(
            main, name, Mock(side_effect=AssertionError("unexpected SQLite access"))
        )


def test_postgres_lifespan_and_health(postgres_main, monkeypatch):
    init = Mock()
    monkeypatch.setattr(pg_store, "init_schema", init)
    counts = {"issues": 5, "comments": 2, "history": 9, "labels": 4}
    table_counts = Mock(return_value=counts)
    monkeypatch.setattr(pg_store, "table_counts", table_counts)

    async def run():
        async with main.lifespan(main.app):
            assert main.health().model_dump() == {
                "service": "mnemosyne",
                "status": "ok",
                "sqlite_path": "postgres",
                "wal_mode": "postgres",
                "counts": counts,
            }

    asyncio.run(run())
    init.assert_called_once_with()
    main.init_db.assert_not_called()
    main.get_connection.assert_not_called()
    table_counts.side_effect = RuntimeError("store unavailable")
    with pytest.raises(HTTPException) as exc:
        main.health()
    assert (exc.value.status_code, exc.value.detail) == (
        503,
        "postgres health probe failed",
    )


@pytest.mark.parametrize(
    "backend,probe_name",
    [
        ("sqlite", "readyz_ping"),
        ("dynamo", "_dynamo_readyz_ping"),
        ("postgres", "_postgres_readyz_ping"),
    ],
)
def test_readyz_selects_probe(monkeypatch, backend, probe_name):
    monkeypatch.setattr(main.settings, "store_backend", backend)
    probes = {
        name: Mock()
        for name in ("readyz_ping", "_dynamo_readyz_ping", "_postgres_readyz_ping")
    }
    for name, probe in probes.items():
        monkeypatch.setattr(main, name, probe)
    assert asyncio.run(main.readyz()) == {"status": "ok"}
    assert {name: probe.call_args_list for name, probe in probes.items()} == {
        name: [call()] if name == probe_name else [] for name in probes
    }


def test_postgres_readyz_wrapper_and_error(postgres_main, monkeypatch):
    ping = Mock()
    monkeypatch.setattr(pg_store, "readyz_ping", ping)
    assert asyncio.run(main.readyz()) == {"status": "ok"}
    ping.assert_called_once_with()
    ping.side_effect = RuntimeError("store unavailable")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.readyz())
    assert (exc.value.status_code, exc.value.detail) == (503, "postgres probe failed")


def test_postgres_readyz_timeout(postgres_main, monkeypatch):
    stop = Event()
    monkeypatch.setattr(main, "_postgres_readyz_ping", lambda: stop.wait(timeout=1))
    monkeypatch.setattr(main, "_READYZ_TIMEOUT_SECONDS", 0.01)
    try:
        with pytest.raises(HTTPException) as exc:
            asyncio.run(main.readyz())
        assert (exc.value.status_code, exc.value.detail) == (
            503,
            "postgres probe timed out",
        )
    finally:
        stop.set()


def test_sqlite_readyz_error(monkeypatch):
    monkeypatch.setattr(main.settings, "store_backend", "sqlite")
    monkeypatch.setattr(
        main, "readyz_ping", Mock(side_effect=sqlite3.OperationalError("busy"))
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.readyz())
    assert (exc.value.status_code, exc.value.detail) == (503, "sqlite probe failed")


def test_postgres_service_has_no_sqlite_dependencies():
    source = Path(pg.__file__).read_text(encoding="utf-8")
    assert not any(
        sql in source for sql in ("BEGIN IMMEDIATE", "INSERT OR IGNORE", "?")
    )
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module]
            assert not {item.name for item in node.names} & {
                "build_issue_dict",
                "read_issue_activity",
                "_next_identifier",
            }
        else:
            continue
        assert not set(modules) & {"sqlite3", "db", "psycopg", "psycopg_pool"}


@pytest.mark.parametrize(
    "scenario",
    [
        "stale_revision",
        "expected_state_mismatch",
        "grooming_transition",
    ],
)
def test_state_conflict_and_grooming_timestamps_pg(script, scenario):
    """COM-33: Parametrized tests for state conflict handling and grooming timestamps (Postgres)."""
    reads = (("FROM issue_comments", (ISSUE,)), ("FROM issue_history", (ISSUE,)))
    
    if scenario == "stale_revision":
        # Stale revision should raise StateConflictError
        # Revision check happens after reads
        script(lock_issue(revision="current"), *reads)
        with pytest.raises(service.StateConflictError, match="activity revision changed"):
            pg.update_state(ISSUE, "Todo", expected_revision="stale")
    
    elif scenario == "expected_state_mismatch":
        # Wrong expected state should raise StateConflictError
        # State check happens before reads
        script(lock_issue(state="Backlog"))
        with pytest.raises(service.StateConflictError, match="expected 'Todo'"):
            pg.update_state(ISSUE, "In Progress", expected_state="Todo")
    
    elif scenario == "grooming_transition":
        # Transition to Grooming should set grooming_started_at
        script(
            lock_issue(state="Backlog"),
            (
                "SET state=%s, started_at=%s, completed_at=%s, grooming_started_at=%s, grooming_completed_at=%s",
                ("Grooming", None, None, NOW, None, ISSUE),
            ),
            *history("state", "Backlog", "Grooming"),
        )
        result = pg.update_state(ISSUE, "Grooming")
        assert result["state"] == "Grooming"
        
        # Transition from Grooming should set grooming_completed_at
        script(
            lock_issue(state="Grooming", grooming_started_at=NOW),
            (
                "SET state=%s, started_at=%s, completed_at=%s, grooming_started_at=%s, grooming_completed_at=%s",
                ("Todo", None, None, NOW, NOW, ISSUE),
            ),
            *history("state", "Grooming", "Todo"),
        )
        result = pg.update_state(ISSUE, "Todo")
        assert result["state"] == "Todo"
