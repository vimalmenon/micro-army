import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
import pytest


def _enter(patches):
    from contextlib import ExitStack

    stack = ExitStack()
    for item in patches:
        stack.enter_context(item)
    return stack


def _patch_day_report(issues):
    return (
        patch.object(
            main.mnemosyne_client, "get_issues", new=AsyncMock(return_value=issues)
        ),
        patch.object(
            main.mnemosyne_client, "get_issue_history", new=AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client, "get_issue_comments", new=AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_timestamps",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_qa_verdict",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_qa_reviewer",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_qa_evidence",
            new=AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client, "get_labels", new=AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client, "get_priority", new=AsyncMock(return_value=None)
        ),
        patch.object(main.retro, "build_retro_report", return_value={"groomed": 0}),
    )


QA_ISSUES = [
    {
        "identifier": "COM-1",
        "qa_verdict": "pass",
        "qa_reviewer": "quality-analyst",
        "qa_evidence": ["https://ci.example.com/runs/1"],
    },
    {
        "identifier": "COM-2",
        "qa_verdict": "fail",
        "qa_reviewer": "",
        "qa_evidence": ["not-a-url"],
    },
    {
        "identifier": "COM-3",
        "qa_verdict": "pass",
        "qa_reviewer": None,
        "qa_evidence": None,
    },
    {
        "identifier": "COM-4",
        "qa_verdict": "unknown",
        "qa_reviewer": "   ",
        "qa_evidence": "ftp://ci.example.com/runs/4",
    },
    {
        "identifier": "COM-5",
        "qa_verdict": "pending",
        "qa_reviewer": "reviewer-x",
        "qa_evidence": "https://ci.example.com/runs/5",
    },
    {"identifier": "COM-6", "title": "no qa fields"},
    "junk",
]


def test_day_report_includes_qa_pass_fail_counts_and_flags():
    with _enter(_patch_day_report(QA_ISSUES)):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["day"] == "2026-12-18"
    assert result["qa_pass"] == 2
    assert result["qa_fail"] == 1
    entries = {entry["identifier"]: entry for entry in result["qa_results"]}
    assert list(entries) == ["COM-1", "COM-2", "COM-3", "COM-4", "COM-5"]
    assert entries["COM-1"]["reviewer_present"] is True
    assert entries["COM-1"]["evidence_present"] is True
    assert entries["COM-2"]["reviewer_present"] is False
    assert entries["COM-2"]["evidence_present"] is False
    assert entries["COM-3"]["reviewer_present"] is False
    assert entries["COM-3"]["evidence_present"] is False
    assert entries["COM-4"]["reviewer_present"] is False
    assert entries["COM-4"]["evidence_present"] is False
    assert entries["COM-5"]["reviewer_present"] is True
    assert entries["COM-5"]["evidence_present"] is True
    assert all(
        isinstance(entry["reviewer_present"], bool) for entry in entries.values()
    )
    assert all(
        isinstance(entry["evidence_present"], bool) for entry in entries.values()
    )


def test_qa_flags_are_derived_from_fields_not_status_or_free_text():
    issues = [
        {
            "identifier": "COM-10",
            "qa_verdict": "pass",
            "qa_reviewer": "quality-analyst",
            "qa_findings": "reviewer: quality-analyst evidence: https://ci.example.com/10",
        },
        {
            "identifier": "COM-11",
            "qa_verdict": "fail",
            "qa_reviewer": "",
            "qa_evidence": [],
        },
    ]

    with _enter(_patch_day_report(issues)):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    entries = {entry["identifier"]: entry for entry in result["qa_results"]}
    assert entries["COM-10"]["reviewer_present"] is True
    assert entries["COM-10"]["evidence_present"] is False
    assert entries["COM-11"]["reviewer_present"] is False
    assert entries["COM-11"]["evidence_present"] is False
    assert result["qa_pass"] == 1
    assert result["qa_fail"] == 1


def test_day_report_without_qa_results_has_zero_counts_and_empty_list():
    with _enter(_patch_day_report([{"identifier": "COM-9"}])):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["qa_pass"] == 0
    assert result["qa_fail"] == 0
    assert result["qa_results"] == []


def test_build_qa_results_skips_non_dict_and_handles_valid_evidence_string():
    results = main.build_qa_results(
        [
            "junk",
            {
                "identifier": "COM-7",
                "qa_verdict": "pass",
                "qa_reviewer": "qa",
                "qa_evidence": "https://ci.example.com/7",
            },
        ]
    )

    assert len(results) == 1
    assert results[0]["identifier"] == "COM-7"
    assert results[0]["reviewer_present"] is True
    assert results[0]["evidence_present"] is True
    assert main.tally_qa_results(results) == (1, 0)
