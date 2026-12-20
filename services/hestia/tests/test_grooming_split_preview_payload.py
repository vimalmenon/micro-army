import asyncio
from unittest.mock import AsyncMock

import grooming
import issue_client
import pytest
from athena_client import UpstreamError
from config import settings
from grooming_models import ProposedSplitItem, SplitPassResponse

SPLIT_PATH = "/internal/grooming/split"


@pytest.fixture
def internal_headers(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "internal-secret")
    return {"X-API-Key": "internal-secret"}


@pytest.fixture
def no_split_writes(monkeypatch):
    mocks = []
    for module, methods in (
        (
            grooming,
            (
                "_split_with_claim",
                "split_story",
                "claim_split_parent",
                "_checkpoint_split",
                "create_issue",
                "update_state",
                "add_comment",
                "update_item_fields",
            ),
        ),
        (issue_client, ("add_label",)),
    ):
        for method in methods:
            mock = AsyncMock()
            monkeypatch.setattr(module, method, mock)
            mocks.append(mock)
    yield
    for mock in mocks:
        mock.assert_not_called()


def test_proposed_split_models_use_snake_case_fields():
    payload = {
        "title": "Child A",
        "size": "S",
        "parent": "COM-1",
        "parent_group": "COM-1",
    }
    item = ProposedSplitItem(**payload)
    response = SplitPassResponse(total=1, split=0, results=[], proposed=[item])

    dumped = response.model_dump()
    assert dumped["proposed"] == [payload]
    assert SplitPassResponse.model_validate(dumped) == response
    assert "proposed" not in SplitPassResponse(total=1).model_dump()


def test_split_route_returns_proposed_payload_without_creating(
    client, internal_headers, no_split_writes, monkeypatch
):
    parent = {
        "identifier": "P",
        "state": "Grooming",
        "title": "Parent",
        "labels": ["profile:admin"],
        "parent": "P",
    }
    backlog = [parent, {"identifier": "T", "state": "Todo"}]
    analysis = {"effort": "M", "affected_files": ["a.py"]}
    plan = [
        {
            "title": title,
            "description": "Implement the change",
            "effort": "S",
            "affected_files": [file],
            "acceptance_criteria": ["Works"],
        }
        for title, file in [(" First child ", "a.py"), ("Second child", "b.py")]
    ]
    plan.append(
        {"title": "Huge child", "effort": "L", "affected_files": ["a", "b", "c", "d"]}
    )
    get_backlog = AsyncMock(return_value=backlog)
    get_analysis = AsyncMock(return_value=analysis)
    plan_split = AsyncMock(return_value=plan)
    monkeypatch.setattr(grooming, "get_backlog", get_backlog)
    monkeypatch.setattr(grooming, "get_analysis", get_analysis)
    monkeypatch.setattr(grooming, "plan_split", plan_split)

    response = client.post(SPLIT_PATH, headers=internal_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["split"] == 0
    assert body["proposed"] == [
        {"title": "First child", "size": "S", "parent": "P", "parent_group": "P"},
        {"title": "Second child", "size": "S", "parent": "P", "parent_group": "P"},
    ]
    [outcome] = body["results"]
    assert outcome["created"] == []
    assert outcome["rejected"] == ["Huge child"]
    get_backlog.assert_awaited_once_with()
    get_analysis.assert_awaited_once_with("P")
    plan_split.assert_awaited_once_with(parent, analysis)


def test_split_preview_skips_analysis_missing_and_existing_children_without_writes(
    client, internal_headers, no_split_writes, monkeypatch
):
    backlog = [
        {"identifier": "A", "state": "Grooming"},
        {"identifier": "B", "state": "Grooming"},
        {"identifier": "B-2", "state": "Todo", "parent": "B"},
        {"identifier": "B-1", "state": "Todo", "parent": "B"},
        {"identifier": "C", "state": "Grooming", "labels": ["split-epic"]},
    ]
    get_analysis = AsyncMock(return_value=None)
    plan_split = AsyncMock()
    monkeypatch.setattr(grooming, "get_backlog", AsyncMock(return_value=backlog))
    monkeypatch.setattr(grooming, "get_analysis", get_analysis)
    monkeypatch.setattr(grooming, "plan_split", plan_split)

    response = client.post(SPLIT_PATH, headers=internal_headers)

    assert response.status_code == 200
    body = response.json()
    assert "proposed" not in body
    missing, existing, split = body["results"]
    assert all(outcome["skipped"] for outcome in body["results"])
    assert missing["reason"] == "analysis unavailable"
    assert existing["reason"] == "already has children"
    assert existing["existing_children"] == ["B-1", "B-2"]
    assert split["reason"] == "already split"
    get_analysis.assert_awaited_once_with("A")
    plan_split.assert_not_awaited()


def test_split_preview_isolates_story_failure_without_writes(
    client, internal_headers, no_split_writes, monkeypatch
):
    backlog = [
        {"identifier": "P", "state": "Grooming"},
        {"identifier": "Q", "state": "Grooming"},
    ]
    monkeypatch.setattr(grooming, "get_backlog", AsyncMock(return_value=backlog))
    monkeypatch.setattr(
        grooming, "get_analysis", AsyncMock(return_value={"effort": "M"})
    )
    plan_split = AsyncMock(side_effect=[UpstreamError("boom"), []])
    monkeypatch.setattr(grooming, "plan_split", plan_split)

    response = client.post(SPLIT_PATH, headers=internal_headers)

    assert response.status_code == 200
    body = response.json()
    assert "proposed" not in body
    failed, inspected = body["results"]
    assert failed == {"identifier": "P", "error": "boom"}
    assert inspected["identifier"] == "Q"
    assert inspected["skipped"] is False
    assert plan_split.await_count == 2


def test_direct_run_split_pass_apply_path_unchanged_and_does_not_return_proposed(
    monkeypatch,
):
    parent = {"identifier": "P", "state": "Grooming"}
    outcome = {"identifier": "P", "created": ["P-1"]}
    apply_split = AsyncMock(return_value=outcome)
    monkeypatch.setattr(grooming, "_split_with_claim", apply_split)

    result = asyncio.run(grooming.run_split_pass(backlog=[parent], limit=1))

    assert result == {"total": 1, "split": 1, "results": [outcome]}
    apply_split.assert_awaited_once_with(parent)


def test_split_preview_limit_counts_inspected_stories_not_skips(
    no_split_writes, monkeypatch
):
    backlog = [
        {"identifier": identifier, "state": "Grooming"}
        for identifier in ("A", "B", "C")
    ]
    analysis = {"effort": "M"}
    get_analysis = AsyncMock(side_effect=[None, analysis])
    plan_split = AsyncMock(return_value=[{"title": "Child", "effort": "S"}])
    monkeypatch.setattr(grooming, "get_analysis", get_analysis)
    monkeypatch.setattr(grooming, "plan_split", plan_split)

    with grooming.split_preview_mode():
        result = asyncio.run(grooming.run_split_pass(backlog=backlog, limit=1))

    assert result["total"] == 2
    assert result["split"] == 0
    assert result["proposed"] == [
        {"title": "Child", "size": "S", "parent": "B", "parent_group": "B"}
    ]
    assert get_analysis.await_count == 2
    plan_split.assert_awaited_once_with(backlog[1], analysis)
