import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import pytest

from models import Report, attach_story_id, extract_bullets_with_story_ids, resolve_report_bullets
from shared.issue_activity import (
    activity_sort_key,
    extract_verbatim_bullets,
    parse_iso,
    read_issue_activity,
)


COMMENT_BODY = (
    "## What went well\n"
    "- COM-101:  two  spaces  \n"
    "- COM-102: first line  \n    indented second line\n\tthird tab\n"
    "- COM-103: café — 日本語 ✨ 🚀\n"
    "## What did not go well\n"
    "- COM-104: QA found issue  \n  continuation\n"
    "- COM-105: reverted déjà-vu"
)
QA_VERDICT_TEXT = "COM-106: QA pass — reviewer café 日本語 ✨\n    kept indentation"
QA_COMMENT_BODY = "## What went well\n- " + QA_VERDICT_TEXT + "\n"


def test_comment_body_bullets_exact_equality():
    result = extract_verbatim_bullets(COMMENT_BODY)

    assert result["went_well"] == [
        "COM-101:  two  spaces  ",
        "COM-102: first line  \n    indented second line\n\tthird tab",
        "COM-103: café — 日本語 ✨ 🚀",
    ]
    assert result["went_wrong"] == [
        "COM-104: QA found issue  \n  continuation",
        "COM-105: reverted déjà-vu",
    ]


def test_qa_verdict_text_exact_equality():
    result = extract_verbatim_bullets(QA_COMMENT_BODY)

    assert result["went_well"] == [QA_VERDICT_TEXT]


def test_every_extracted_bullet_cites_story_id():
    bullets = [
        bullet
        for body in (COMMENT_BODY, QA_COMMENT_BODY)
        for section in extract_verbatim_bullets(body).values()
        for bullet in section
    ]
    assert all(re.search(r"\bCOM-\d+\b", bullet) for bullet in bullets)

    story_ids = ["COM-101", "COM-102", "COM-103", "COM-104", "COM-105", "COM-106"]
    records = [
        {"identifier": story_id, "bullets": [bullet]}
        for story_id, bullet in zip(story_ids, bullets, strict=True)
    ]
    extracted = extract_bullets_with_story_ids(records)

    assert len(extracted) == len(bullets)
    assert [entry["story_id"] for entry in extracted] == story_ids
    assert [entry["text"] for entry in extracted] == bullets
    assert attach_story_id([QA_VERDICT_TEXT], "COM-106")[0] == {
        "story_id": "COM-106",
        "text": QA_VERDICT_TEXT,
    }


@pytest.mark.parametrize(
    ("body", "first_bullet"),
    [(COMMENT_BODY, "COM-101:  two  spaces  "), (QA_COMMENT_BODY, QA_VERDICT_TEXT)],
    ids=["comment", "qa-verdict"],
)
def test_no_normalization_fidelity(body, first_bullet):
    result = extract_verbatim_bullets(body)

    assert result["went_well"][0] == first_bullet
    for section in result.values():
        for bullet in section:
            assert bullet in body


@pytest.mark.parametrize(
    ("value", "hour"),
    [
        ("2026-12-18", 0),
        ("2026-12-18T10:00:00Z", 10),
        ("2026-12-18T12:00:00+02:00", 10),
    ],
)
def test_parse_iso_normalizes_to_utc(value, hour):
    result = parse_iso(value)

    assert result == datetime(2026, 12, 18, hour, tzinfo=timezone.utc)
    assert result.tzinfo is timezone.utc


@pytest.mark.parametrize(
    "value", [None, 123, "nope", "9999-12-31T23:59:59-14:00"]
)
def test_parse_iso_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        parse_iso(value)


def test_activity_sort_key_keeps_id_with_valid_and_invalid_timestamps():
    assert activity_sort_key({"id": "c2", "at": "nope"}, "at") == (True, None, "c2")
    assert activity_sort_key({"id": "c1", "at": "2026-12-18"}, "at") == (
        False,
        datetime(2026, 12, 18, tzinfo=timezone.utc),
        "c1",
    )


def test_read_issue_activity_orders_rows_and_revises_on_state_change():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE issue_comments (id, issue_id, author, body, created_at);
            INSERT INTO issue_comments VALUES
                ('c2', 'COM-1', 'QA', 'second', '2026-12-18'),
                ('c1', 'COM-1', 'Dev', 'first  ', '2026-12-19'),
                ('c0', 'COM-2', 'QA', 'unrelated', '2026-12-18');
            CREATE TABLE issue_history (id, issue_id, field, old_value, new_value, actor, at);
            INSERT INTO issue_history VALUES
                ('h2', 'COM-1', 'state', 'Todo', 'In Progress', 'Dev', '2026-12-18'),
                ('h1', 'COM-1', 'state', 'In Progress', 'In Review', 'Dev', '2026-12-19'),
                ('h0', 'COM-2', 'state', 'Todo', 'Done', 'QA', '2026-12-18');
            """
        )

        result = read_issue_activity(conn, "COM-1", "In Review")

        assert result["state"] == "In Review"
        assert result["comments"] == [
            dict(id="c1", issue_id="COM-1", author="Dev", body="first  ", created_at="2026-12-19"),
            dict(id="c2", issue_id="COM-1", author="QA", body="second", created_at="2026-12-18"),
        ]
        assert result["history"] == [
            dict(
                id="h1", issue_id="COM-1", field="state", old_value="In Progress",
                new_value="In Review", actor="Dev", at="2026-12-19",
            ),
            dict(
                id="h2", issue_id="COM-1", field="state", old_value="Todo",
                new_value="In Progress", actor="Dev", at="2026-12-18",
            ),
        ]
        assert re.fullmatch(r"[0-9a-f]{64}", result["revision"])
        assert read_issue_activity(conn, "COM-1", "In Review") == result
        assert read_issue_activity(conn, "COM-1", "Done")["revision"] != result["revision"]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, ["no data"]),
        ({"comment_text": "  "}, ["no data"]),
        ({"comment": "x"}, []),
        ({"comment": "x", "bullets": ("COM-1: a",)}, ["COM-1: a"]),
        ({"comment": "x", "bullets": ["COM-1: a"], "story_id": True}, []),
    ],
)
def test_resolve_report_bullets(kwargs, expected):
    assert resolve_report_bullets(**kwargs) == expected


def test_resolve_report_bullets_attaches_story_id_without_rewriting_verdict():
    assert resolve_report_bullets(
        comment_text="x",
        qa_verdict_text="y",
        bullets=[QA_VERDICT_TEXT],
        story_id="COM-106",
    ) == [{"story_id": "COM-106", "text": QA_VERDICT_TEXT}]


def test_attach_story_id_skips_missing_text_and_preserves_supported_fields():
    assert attach_story_id(None, "COM-1") == []
    bullets = [
        "ok",
        {"text": "dict text"},
        {"body": "body text"},
        {"bullet": "bullet text"},
        {"line": "line text"},
        {"text": "   "},
        None,
    ]
    assert attach_story_id(bullets, "COM-2") == [
        {"story_id": "COM-2", "text": text}
        for text in ("ok", "dict text", "body text", "bullet text", "line text")
    ]


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        ({"story_id": "COM-7", "bullets": None}, []),
        ({"identifier": "COM-8", "items": "single"}, [{"story_id": "COM-8", "text": "single"}]),
        ({"identifier": "COM-9", "bullets": 123}, []),
        (
            {"identifier": "COM-10", "bullets": [{"identifier": "COM-11", "text": "own id"}]},
            [{"story_id": "COM-11", "text": "own id"}],
        ),
        ([("COM-12", {"body": "tuple bullet"})], [{"story_id": "COM-12", "text": "tuple bullet"}]),
        ({"bullets": ["missing id"]}, []),
    ],
)
def test_extract_bullets_with_story_ids_accepts_record_variants(records, expected):
    assert extract_bullets_with_story_ids(records) == expected


def test_report_defaults_to_empty_bullets():
    assert Report().bullets == []
