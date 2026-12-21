import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import pytest

from shared.issue_activity import (
    activity_sort_key,
    extract_verbatim_bullets,
    parse_iso,
    read_issue_activity,
)


def test_extract_verbatim_bullets_preserves_sections_and_continuations():
    body = (
        "## What went well\n"
        "- first line  \n"
        "    continued\n"
        "plain text\n"
        "## Notes\n"
        "- ignored\n"
        "## What went wrong\n"
        "- broke"
    )
    assert extract_verbatim_bullets(body) == {
        "went_well": ["first line  \n    continued"],
        "went_wrong": ["broke"],
    }


@pytest.mark.parametrize(
    "value, expected",
    [
        ("2026-12-18", datetime(2026, 12, 18, tzinfo=timezone.utc)),
        ("2026-12-18T10:30:00Z", datetime(2026, 12, 18, 10, 30, tzinfo=timezone.utc)),
        (
            "2026-12-18T01:30:00+02:00",
            datetime(2026, 12, 17, 23, 30, tzinfo=timezone.utc),
        ),
        ("2026-12-18T10:30:00", datetime(2026, 12, 18, 10, 30, tzinfo=timezone.utc)),
    ],
)
def test_parse_iso_normalizes_to_utc(value, expected):
    timestamp = parse_iso(value)
    assert timestamp == expected
    assert timestamp.tzinfo is timezone.utc


@pytest.mark.parametrize("value", [None, 123, "nope", "0001-01-01T00:00:00+01:00"])
def test_invalid_timestamp_raises_only_when_parsing_directly(value):
    with pytest.raises(ValueError):
        parse_iso(value)
    assert activity_sort_key({"id": "c1", "created_at": value}, "created_at") == (
        True,
        None,
        "c1",
    )


def test_activity_sort_key_handles_missing_and_naive_timestamps():
    assert activity_sort_key({"id": "c1"}, "created_at") == (True, None, "c1")
    assert activity_sort_key(
        {"id": "c2", "created_at": "2026-12-18T10:30:00"}, "created_at"
    ) == (False, datetime(2026, 12, 18, 10, 30, tzinfo=timezone.utc), "c2")


@pytest.fixture
def activity_conn():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE issue_comments(id, issue_id, author, body, created_at);
            CREATE TABLE issue_history(id, issue_id, field, old_value, new_value, actor, at);
            """
        )
        yield conn


def test_read_issue_activity_orders_matching_rows_by_id(activity_conn):
    activity_conn.executescript(
        """
        INSERT INTO issue_comments VALUES
            ('c2', 'COM-1', 'Ada', 'second', '2026-12-18'),
            ('c1', 'COM-1', 'Ada', 'first', '2026-12-19'),
            ('c0', 'COM-2', 'Ada', 'unrelated', '2026-12-18');
        INSERT INTO issue_history VALUES
            ('h2', 'COM-1', 'state', 'Open', 'In Review', 'Ada', '2026-12-18'),
            ('h1', 'COM-1', 'state', 'Todo', 'Open', 'Ada', '2026-12-19'),
            ('h0', 'COM-2', 'state', 'Todo', 'Open', 'Ada', '2026-12-18');
        """
    )
    activity = read_issue_activity(activity_conn, "COM-1", "In Review")
    revision = activity.pop("revision")
    assert activity["state"] == "In Review"
    assert [row["id"] for row in activity["comments"]] == ["c1", "c2"]
    assert [row["id"] for row in activity["history"]] == ["h1", "h2"]
    encoded = json.dumps(activity, sort_keys=True, separators=(",", ":")).encode()
    assert revision == hashlib.sha256(encoded).hexdigest()


def test_read_issue_activity_returns_stable_revision_for_empty_tables(activity_conn):
    activity = read_issue_activity(activity_conn, "COM-1", "In Review")
    assert activity == {
        "state": "In Review",
        "comments": [],
        "history": [],
        "revision": activity["revision"],
    }
    assert re.fullmatch(r"[0-9a-f]{64}", activity["revision"])
    assert read_issue_activity(activity_conn, "COM-1", "In Review") == activity


def test_read_issue_activity_returns_no_rows_for_unrelated_identifier(activity_conn):
    activity_conn.executescript(
        """
        INSERT INTO issue_comments VALUES
            ('c1', 'COM-2', 'Ada', 'other story', '2026-12-18');
        INSERT INTO issue_history VALUES
            ('h1', 'COM-2', 'state', 'Todo', 'Open', 'Ada', '2026-12-18');
        """
    )
    activity = read_issue_activity(activity_conn, "COM-1", "In Review")
    assert activity["comments"] == []
    assert activity["history"] == []
    assert re.fullmatch(r"[0-9a-f]{64}", activity["revision"])
