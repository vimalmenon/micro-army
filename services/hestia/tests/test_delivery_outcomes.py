import asyncio
from unittest.mock import AsyncMock

import pytest

import delivery_outcomes as delivery
import retro

DAY = "2026-12-22"
STAMP = f"{DAY}T10:00:00Z"
STORY = "https://admin.completeautomate.com/stories/COM-1"
PR = "https://github.com/vimalmenon/web/pull/1"
EVENT = {
    "issue_id": "COM-1",
    "field": "state",
    "old_value": " done ",
    "new_value": "in progress",
    "at": STAMP,
}
RELEASE = {
    "repo": "web",
    "number": 1,
    "title": "Ship com-1",
    "merged_at": STAMP,
    "html_url": PR,
}


@pytest.fixture
def store(monkeypatch):
    async def save(**row):
        return row

    mock = AsyncMock(side_effect=save)
    monkeypatch.setattr(delivery, "record_outcome", mock)
    return mock


@pytest.mark.parametrize("verdict", ["pass", "fail"])
def test_qa_outcome(verdict, store):
    review = {
        "identifier": "COM-1",
        "verdict": verdict,
        "findings": "Observed result",
        "evidence": ["/relative", PR] if verdict == "pass" else [],
        "reviewed_at": STAMP,
        "reviewer": "reviewer",
    }
    row = asyncio.run(delivery.capture_qa_outcome(review, agent_id="quality-analyst"))
    assert row["signal"] == f"qa_{verdict}"
    assert row["source"] == row["story_id"] == "COM-1"
    assert row["timestamp"] == STAMP and row["agent_id"] == "quality-analyst"
    assert row["evidence_links"] == ([PR, STORY] if verdict == "pass" else [STORY])
    assert all(link.startswith("https://") for link in row["evidence_links"])


def test_qa_invalid_verdict_and_capture_errors_are_fail_soft(store, caplog):
    assert (
        asyncio.run(
            delivery.capture_qa_outcome(
                {
                    "identifier": "COM-1",
                    "verdict": "maybe",
                    "findings": "",
                    "evidence": [],
                    "reviewed_at": STAMP,
                    "reviewer": "qa",
                },
                agent_id="quality-analyst",
            )
        )
        is None
    )
    store.side_effect = RuntimeError("offline")
    row = asyncio.run(
        delivery.capture_qa_outcome(
            {
                "identifier": "COM-1",
                "verdict": "fail",
                "findings": "Retry",
                "evidence": [],
                "reviewed_at": STAMP,
                "reviewer": "qa",
            },
            agent_id="quality-analyst",
        )
    )
    assert row is None
    assert "Could not capture qa_fail for COM-1" in caplog.text


def test_qa_capture_timeout_is_fail_soft(store, monkeypatch, caplog):
    async def blocked(**_):
        await asyncio.Event().wait()

    store.side_effect = blocked
    monkeypatch.setattr(delivery, "CAPTURE_TIMEOUT", 0.001)
    row = asyncio.run(
        delivery.capture_qa_outcome(
            {
                "identifier": "COM-1",
                "verdict": "fail",
                "findings": "Retry",
                "evidence": [],
                "reviewed_at": STAMP,
                "reviewer": "qa",
            },
            agent_id="quality-analyst",
        )
    )
    assert row is None
    assert "Could not capture qa_fail for COM-1" in caplog.text


def test_lifecycle_detection_and_failure_continuation(store, caplog):
    history = [
        EVENT,
        {**EVENT, "issue_id": "COM-2", "new_value": " Archived "},
        {**EVENT, "issue_id": "COM-3", "new_value": "Canceled"},
        {**EVENT, "new_value": "Done"},
        {**EVENT, "old_value": "Todo"},
        {**EVENT, "field": "title"},
        {**EVENT, "at": "2026-12-21T00:00:00Z"},
        {**EVENT, "issue_id": None},
    ]
    issues = [
        {"identifier": "COM-1", "url": PR},
        {"identifier": "COM-2", "url": "/old"},
    ]
    rows = delivery.detect_lifecycle_outcomes(issues, history, day=DAY)
    assert [row["signal"] for row in rows] == [
        "story_reopened",
        "story_dropped",
        "story_dropped",
    ]
    assert [row["story_id"] for row in rows] == ["COM-1", "COM-2", "COM-3"]
    assert rows[0]["timestamp"] == STAMP
    assert rows[0]["evidence_links"] == [STORY, PR]
    assert rows[1]["evidence_links"] == [
        "https://admin.completeautomate.com/stories/COM-2"
    ]
    assert rows[0]["agent_id"] == "product-owner"
    assert rows[0]["evidence"] == "Done -> In Progress"

    store.side_effect = [RuntimeError("offline"), rows[1], rows[2]]
    saved = asyncio.run(delivery.capture_lifecycle_outcomes(issues, history, day=DAY))
    assert saved == [rows[1], rows[2]]
    assert store.await_count == 3
    assert "Could not capture story_reopened for COM-1" in caplog.text


def test_digest_attributes_same_report_to_both_agents(store):
    rows = asyncio.run(
        delivery.capture_retro_digest(
            {
                "day": DAY,
                "completed": 1,
                "groomed": 2,
                "qa_pass": 3,
                "qa_fail": 4,
            }
        )
    )
    assert {row["agent_id"] for row in rows} == {"product-owner", "oracle"}
    assert all(row["story_id"] == row["source"] == f"retro:{DAY}" for row in rows)
    assert all(
        row["signal"] == "retro_digest" and "qa_fail=4" in row["evidence"]
        for row in rows
    )
    assert all(
        row["evidence_links"] == ["https://admin.completeautomate.com/stories/retro"]
        for row in rows
    )


def test_pr_classification_and_batch_deduplication(store, caplog):
    revert = {
        **RELEASE,
        "number": 2,
        "html_url": "/relative",
        "title": 'rEvErT "Ship COM-1" (#2)',
    }
    broken = {"repo": "web", "number": 3}
    rows = asyncio.run(delivery.capture_pr_outcomes([RELEASE, RELEASE, revert, broken]))
    assert [row["signal"] for row in rows] == ["pr_merged", "pr_reverted"]
    assert rows[0]["story_id"] == "COM-1"
    assert rows[1]["story_id"] == "COM-1"
    assert rows[1]["evidence"].startswith("Reverted PR #2 in web:")
    assert rows[0]["evidence_links"] == [PR]
    assert rows[1]["evidence_links"] == ["https://github.com/vimalmenon/web/pull/2"]
    assert "Could not classify PR outcome" in caplog.text
    assert store.await_count == 2


def test_retro_hook_captures_a_story_with_only_an_update_timestamp(store, monkeypatch):
    monkeypatch.setenv("HESTIA_API_KEY", "retro-test")
    fetch = AsyncMock(return_value=[EVENT])
    monkeypatch.setattr(retro.mnemosyne_client, "get_issue_history", fetch)
    report = asyncio.run(
        retro.run_retro_daily(
            api_key="retro-test",
            day=DAY,
            fetch_issues=AsyncMock(
                return_value=[{"identifier": "COM-1", "updated_at": STAMP}]
            ),
            fetch_comments=AsyncMock(return_value=[]),
        )
    )
    assert report["day"] == DAY and report["completed"] == 0
    fetch.assert_awaited_once_with(identifiers=["COM-1"])
    assert [call.kwargs["signal"] for call in store.await_args_list] == [
        "story_reopened",
        "retro_digest",
        "retro_digest",
    ]
    assert all(
        link.startswith("https://")
        for call in store.await_args_list
        for link in call.kwargs["evidence_links"]
    )


def test_release_notes_response_survives_capture_failure(
    client, admin_headers, store, monkeypatch, caplog
):
    fetch = AsyncMock(return_value=[RELEASE])
    monkeypatch.setattr("src.main.get_release_notes", fetch)
    store.side_effect = RuntimeError("offline")
    response = client.get("/api/v1/release-notes", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"releases": [RELEASE]}
    assert store.await_args.kwargs["signal"] == "pr_merged"
    assert "Could not capture pr_merged for COM-1" in caplog.text
