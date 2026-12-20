import asyncio
import json
import logging
from unittest.mock import AsyncMock, call

import grooming
import main
import pytest
from athena_client import UpstreamError
from fastapi.responses import JSONResponse
from grooming_models import ProposedSplitItem, SplitPassResponse
from pydantic import ValidationError

PARENT = {"identifier": "COM-100", "state": "Grooming"}


@pytest.fixture
def issue_mocks(monkeypatch):
    mocks = {
        "get_backlog": AsyncMock(return_value=[PARENT]),
        "create_issue": AsyncMock(),
        "update_state": AsyncMock(),
        "delete_issue": AsyncMock(),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(main, name, mock)
    return mocks


def test_split_preview_proposes_small_children_grouped_by_parent(monkeypatch):
    analysis = {"effort": "M"}
    get_backlog = AsyncMock(return_value=[PARENT])
    get_analysis = AsyncMock(return_value=analysis)
    plan_split = AsyncMock(
        return_value=[
            {
                "title": " Add validation ",
                "effort": "S",
                "affected_files": ["api.py"],
            },
            {
                "title": "Document errors",
                "effort": "S",
                "affected_files": ["README.md"],
            },
            {"title": "Rewrite the API", "effort": "L"},
        ]
    )
    create_issue = AsyncMock()
    monkeypatch.setattr(grooming, "get_backlog", get_backlog)
    monkeypatch.setattr(grooming, "get_analysis", get_analysis)
    monkeypatch.setattr(grooming, "plan_split", plan_split)
    monkeypatch.setattr(grooming, "create_issue", create_issue)

    with grooming.split_preview_mode():
        result = asyncio.run(grooming.run_split_pass())

    expected = [
        {"title": title, "size": "S", "parent": "COM-100", "parent_group": "COM-100"}
        for title in ("Add validation", "Document errors")
    ]
    assert result["total"] == 1
    assert result["split"] == 0
    assert result["proposed"] == expected
    assert SplitPassResponse.model_validate(result).model_dump()["proposed"] == expected
    [outcome] = result["results"]
    assert outcome["rejected"] == ["Rewrite the API"]
    assert outcome["created"] == []
    get_backlog.assert_awaited_once_with()
    get_analysis.assert_awaited_once_with("COM-100")
    plan_split.assert_awaited_once_with(PARENT, analysis)
    create_issue.assert_not_awaited()


def test_apply_creates_only_accepted_items(issue_mocks):
    issue_mocks["create_issue"].side_effect = [
        {"identifier": "COM-101"},
        {"identifier": "COM-102"},
    ]
    response = asyncio.run(
        main._apply_grooming_split(
            main.SplitApplyRequest(
                parent_identifier="COM-100",
                items=[
                    main.SplitApplyItem(title="Add validation"),
                    main.SplitApplyItem(title="Document errors"),
                ],
            )
        )
    )

    assert isinstance(response, main.SplitApplyResponse)
    assert response.created == ["COM-101", "COM-102"]
    assert [entry.args[0] for entry in issue_mocks["create_issue"].await_args_list] == [
        "Add validation",
        "Document errors",
    ]
    assert issue_mocks["update_state"].await_args_list == [
        call("COM-101", "Todo"),
        call("COM-102", "Todo"),
    ]
    issue_mocks["delete_issue"].assert_not_called()


def test_repeated_apply_reuses_existing_child(issue_mocks):
    existing_child = {
        "identifier": "COM-101",
        "title": " ADD   VALIDATION ",
        "parent": "COM-100",
    }
    issue_mocks["get_backlog"].side_effect = [[PARENT], [PARENT, existing_child]]
    issue_mocks["create_issue"].return_value = {"identifier": "COM-101"}
    request = main.SplitApplyRequest(
        parent_identifier="COM-100",
        items=[main.SplitApplyItem(title="Add validation")],
    )

    first = asyncio.run(main._apply_grooming_split(request))
    second = asyncio.run(main._apply_grooming_split(request))

    assert isinstance(first, main.SplitApplyResponse)
    assert first.created == ["COM-101"]
    assert isinstance(second, main.SplitApplyResponse)
    assert second.created == []
    assert second.existing == ["COM-101"]
    issue_mocks["create_issue"].assert_called_once()
    issue_mocks["update_state"].assert_awaited_once_with("COM-101", "Todo")


def test_apply_returns_502_and_rolls_back_after_upstream_failure(issue_mocks, caplog):
    issue_mocks["create_issue"].side_effect = [
        {"identifier": "COM-101"},
        UpstreamError("issue service unavailable"),
    ]
    request = main.SplitApplyRequest(
        parent_identifier="COM-100",
        items=[
            main.SplitApplyItem(title="Add validation"),
            main.SplitApplyItem(title="Document errors"),
        ],
    )

    with caplog.at_level(logging.ERROR, logger=main.logger.name):
        response = asyncio.run(main._apply_grooming_split(request))

    assert isinstance(response, JSONResponse)
    assert response.status_code == 502
    assert json.loads(response.body) == {
        "detail": "issue service unavailable",
        "error": "issue service unavailable",
        "parent": "COM-100",
        "created": [],
        "existing": [],
        "rolled_back": ["COM-101"],
        "skipped": [],
    }
    assert (
        main.logger.name,
        logging.ERROR,
        "grooming split apply failed for COM-100: issue service unavailable",
    ) in caplog.record_tuples
    issue_mocks["delete_issue"].assert_awaited_once_with("COM-101")


def test_apply_ignores_non_dict_backlog_and_logs_rollback_failure(issue_mocks, caplog):
    issue_mocks["get_backlog"].return_value = [PARENT, None, "junk"]
    issue_mocks["create_issue"].side_effect = [
        {"identifier": "COM-101"},
        UpstreamError("write failed"),
    ]
    issue_mocks["delete_issue"].side_effect = RuntimeError("cleanup failed")

    with caplog.at_level(logging.ERROR, logger=main.logger.name):
        response = asyncio.run(
            main._apply_grooming_split(
                main.SplitApplyRequest(
                    parent_identifier="COM-100",
                    items=[
                        main.SplitApplyItem(title="Add validation"),
                        main.SplitApplyItem(title="Document errors"),
                    ],
                )
            )
        )

    assert isinstance(response, JSONResponse)
    assert response.status_code == 502
    assert json.loads(response.body)["rolled_back"] == []
    assert json.loads(response.body)["error"] == "write failed"
    issue_mocks["update_state"].assert_awaited_once_with("COM-101", "Todo")
    assert any(
        "grooming split apply rollback failed for COM-101: cleanup failed" in message
        for _, _, message in caplog.record_tuples
    )


def test_proposed_split_item_requires_parent_group():
    with pytest.raises(ValidationError) as exc_info:
        ProposedSplitItem.model_validate(
            {"title": "Add validation", "parent": "COM-100"}
        )

    assert [(err["loc"], err["type"]) for err in exc_info.value.errors()] == [
        (("parent_group",), "missing")
    ]
