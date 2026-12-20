import asyncio
import logging
from unittest.mock import AsyncMock, Mock, patch

import pytest

import backfill_story_structure
import main


def test_reader_awaits_story_partition_query_and_preserves_text():
    body = "  First line\nSecond line \u2603  "
    verdict = "  QA passed\n\u2713  "
    records = [
        None,
        {"app": "message", "id": "COM-1", "qa_verdict": "wrong app"},
        {"id": "COM-2", "qa_verdict": "wrong story"},
        {
            "app": main.STORY_APP,
            "id": "internal-id",
            "identifier": "COM-1",
            "comments": [{"body": body, "text": "unused"}, {"text": "second comment"}],
            "qa_verdict": verdict,
            "qa_verdict_text": "unused",
        },
    ]
    with patch.object(main.dynamo, "query", AsyncMock(return_value=records)) as query:
        result = asyncio.run(main.read_story_comment_and_qa_text("COM-1"))

    assert main.STORY_APP is backfill_story_structure.STORY_APP
    assert main.STORY_APP == main.STORY_PARTITION
    query.assert_awaited_once_with(
        main.settings.dynamo_table_name,
        key_condition_expression="app = :app",
        expression_attr_values={":app": main.STORY_PARTITION},
    )
    assert result == {"comments": [body, "second comment"], "qa_verdict": verdict}


@pytest.mark.parametrize(
    ("fields", "expected_comments", "expected_verdict"),
    [
        ({"qa_verdict": "passed"}, [], "passed"),
        ({"comments": ["  raw\ncomment  ", ""]}, ["  raw\ncomment  ", ""], ""),
        ({}, [], ""),
        ({"comments": "invalid", "qa_verdict": None, "qa_verdict_text": 42}, [], ""),
        (
            {"comments": None, "qa_verdict": 42, "qa_verdict_text": "fallback"},
            [],
            "fallback",
        ),
        (
            {"comments": [None, 7, [], {}, {"body": 1, "text": "valid"}, {"text": 2}]},
            ["valid"],
            "",
        ),
    ],
)
def test_reader_handles_missing_and_malformed_fields(
    fields, expected_comments, expected_verdict
):
    records = [{"id": "COM-1", **fields}]
    with patch.object(main.dynamo, "query", AsyncMock(return_value=records)):
        result = asyncio.run(main.read_story_comment_and_qa_text("COM-1"))

    assert result == {"comments": expected_comments, "qa_verdict": expected_verdict}


def test_reader_supports_synchronous_query():
    records = [{"id": "COM-1", "qa_verdict": "passed"}]
    with patch.object(main.dynamo, "query", Mock(return_value=records)):
        result = asyncio.run(main.read_story_comment_and_qa_text("COM-1"))

    assert result == {"comments": [], "qa_verdict": "passed"}


def test_reader_returns_empty_when_no_story_matches():
    records = [{"app": "message", "id": "COM-1"}, {"id": "COM-2"}]
    with patch.object(main.dynamo, "query", AsyncMock(return_value=records)):
        result = asyncio.run(main.read_story_comment_and_qa_text("COM-1"))

    assert result == {"comments": [], "qa_verdict": ""}


def test_reader_logs_query_failure_and_returns_empty(caplog):
    with patch.object(
        main.dynamo, "query", AsyncMock(side_effect=RuntimeError("offline"))
    ):
        result = asyncio.run(main.read_story_comment_and_qa_text("COM-1"))

    assert result == {"comments": [], "qa_verdict": ""}
    assert (
        main.__name__,
        logging.ERROR,
        "failed to read story comment/QA text for COM-1: offline",
    ) in caplog.record_tuples
