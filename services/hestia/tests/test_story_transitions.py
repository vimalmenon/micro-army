"""Tests for story state transitions."""

import asyncio
import json
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import po
import pytest
from athena_client import UpstreamError
from po import NotReadyError, create_story, decide_next, pick_story, transition_story
from src import main
from story_structure import PLACEHOLDER_ACCEPTANCE_CRITERIA


def _ready_backlog() -> list[dict]:
    return [
        {
            "identifier": "COM-1",
            "title": "T",
            "state": "Backlog",
            "description": "## 2. Acceptance Criteria\nAC\n## 3. Test Plan\nTests",
            "parent": "COM-0",
            "priority": 2,
        }
    ]


def test_transition_story_moves_to_ready():
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Ready"))

    assert result == {"identifier": "COM-1", "state": "Ready"}
    update_state.assert_awaited_once_with("COM-1", "Ready")


def test_transition_to_ready_rejects_unready_story():
    story = {
        "identifier": "COM-1",
        "title": "T",
        "state": "Backlog",
        "description": "",
        "parent": None,
        "priority": None,
    }
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[story])),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(po.NotReadyError, match="unmet requirements"),
    ):
        asyncio.run(transition_story("COM-1", "Ready"))

    update_state.assert_not_awaited()


def test_transition_to_ready_accepts_ready_story():
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Ready"))

    assert result == {"identifier": "COM-1", "state": "Ready"}
    update_state.assert_awaited_once_with("COM-1", "Ready")


def test_transition_story_moves_to_blocked():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Blocked"))

    assert result == {"identifier": "COM-1", "state": "Blocked"}
    update_state.assert_awaited_once_with("COM-1", "Blocked")


def test_transition_story_moves_to_todo():
    """The 'pick up now' flow lands stories in Todo."""
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Todo"))

    assert result == {"identifier": "COM-1", "state": "Todo"}
    update_state.assert_awaited_once_with("COM-1", "Todo")


@pytest.mark.parametrize("state", ["Bogus", "Done"])
def test_transition_story_rejects_unsupported_state(state):
    with (
        patch(
            "po._ensure_editable", new=AsyncMock(side_effect=UpstreamError("not found"))
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(UpstreamError, match=f"unsupported transition state: {state}"),
    ):
        asyncio.run(transition_story("COM-1", state))

    update_state.assert_not_awaited()


@pytest.mark.parametrize("state", ["In Progress", "Done"])
def test_transition_rejects_placeholder_only_acceptance_criteria(state):
    with (
        patch("po._ensure_editable", new=AsyncMock(return_value={"title": "T"})),
        patch(
            "po._load_story_specs_item",
            new=AsyncMock(
                return_value={"acceptance_criteria": PLACEHOLDER_ACCEPTANCE_CRITERIA}
            ),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(
            UpstreamError, match=f"placeholder-only acceptance criteria.*{state}"
        ),
    ):
        asyncio.run(transition_story("COM-1", state))
    update_state.assert_not_awaited()


def test_done_still_requires_qa_with_real_acceptance_criteria():
    with (
        patch("po._ensure_editable", new=AsyncMock(return_value={"title": "T"})),
        patch(
            "po._load_story_specs_item",
            new=AsyncMock(return_value={"acceptance_criteria": "Verify the result"}),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(UpstreamError, match="unsupported transition state: Done"),
    ):
        asyncio.run(transition_story("COM-1", "Done"))
    update_state.assert_not_awaited()


def test_transition_story_rejects_terminal_story():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(
                return_value={
                    "identifier": "COM-1",
                    "title": "X",
                    "state": "Done",
                }
            ),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(transition_story("COM-1", "Ready"))

    update_state.assert_not_awaited()


@pytest.mark.parametrize("state", sorted(po._ACTIVE_STATES))
def test_transition_story_accepts_every_active_state(state):
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"title": "T", "state": "In Progress"}),
        ),
        patch(
            "po.get_item_strict",
            new=AsyncMock(return_value={"acceptance_criteria": "AC"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po.update_item_fields", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", state))

    assert result == {"identifier": "COM-1", "state": state}
    update_state.assert_awaited_once_with("COM-1", state)


@pytest.mark.parametrize(
    "current, criteria, error",
    [
        ("Ready", "AC", "story must be In Progress"),
        ("In Progress", "", "acceptance criteria are required"),
        (
            "In Progress",
            PLACEHOLDER_ACCEPTANCE_CRITERIA,
            "acceptance criteria are required",
        ),
    ],
)
def test_transition_to_review_rejects_unready_stories(current, criteria, error):
    with (
        patch(
            "po.get_issue", new=AsyncMock(return_value={"title": "T", "state": current})
        ),
        patch(
            "po.get_item_strict",
            new=AsyncMock(return_value={"acceptance_criteria": criteria}),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(UpstreamError, match=error),
    ):
        asyncio.run(transition_story("COM-1", "In Review"))
    update_state.assert_not_awaited()


def test_transition_story_propagates_update_state_failure():
    update_state = AsyncMock(side_effect=UpstreamError("boom"))
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=update_state),
        patch("po._audit", new=AsyncMock()) as audit,
    ):
        with pytest.raises(UpstreamError, match="boom"):
            asyncio.run(transition_story("COM-1", "Ready"))

    update_state.assert_awaited_once_with("COM-1", "Ready")
    audit.assert_not_awaited()


@pytest.mark.parametrize(
    "state, error",
    [
        ("Bogus", "unsupported intake state"),
        (" in REVIEW ", "In Review cannot be used as an intake state"),
    ],
)
def test_create_story_rejects_unsupported_intake_state(state, error):
    with (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(return_value={"description": "d"}),
        ) as refine,
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-1"}),
        ) as create_issue,
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()) as audit,
    ):
        with pytest.raises(UpstreamError, match=error):
            asyncio.run(create_story("T", state=state, acceptance_criteria="AC"))

    refine.assert_not_awaited()
    create_issue.assert_not_awaited()
    update_state.assert_not_awaited()
    audit.assert_not_awaited()


def test_pick_story_rejects_story_failing_definition_of_ready():
    story = {
        "identifier": "COM-1",
        "title": "T",
        "state": "Backlog",
        "description": "",
        "parent": None,
        "priority": None,
    }
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[story])),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(NotReadyError),
    ):
        asyncio.run(pick_story("COM-1"))

    update_state.assert_not_awaited()


def test_create_story_accepts_active_intake_state(split_store):
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(
                return_value={"description": _ready_backlog()[0]["description"]}
            ),
        ),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-1"}),
        ),
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(
            create_story("T", priority=2, parent_id="COM-0", state="Ready")
        )

    update_state.assert_awaited_once_with("COM-1", "Ready")
    assert result["state"] == "Ready"


def test_create_story_rejects_unready_draft_before_persisting():
    with (
        patch("po.review_and_refine_story", new=AsyncMock(return_value={})),
        patch("po.create_issue", new=AsyncMock()) as create,
        patch("po.classify_story_on_create", new=AsyncMock()) as classify,
        pytest.raises(NotReadyError, match="Story breakdown"),
    ):
        asyncio.run(create_story("Unready main story", state="Ready"))
    create.assert_not_awaited()
    classify.assert_not_awaited()


def test_decide_next_pick_swallows_definition_of_ready_rejection():
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(
                side_effect=NotReadyError(
                    "story is not ready; unmet requirements: Sized — ..."
                )
            ),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po.record_decision", new=AsyncMock()),
    ):
        result = asyncio.run(decide_next("COM-1", "T", "pick"))

    assert result["decision"] == "pick"
    update_state.assert_not_awaited()


def test_lead_stage_transition_persists_to_clio_with_state_transition_history(caplog):
    lead = {
        "id": "lead-1475",
        "app": "CA#Lead",
        "stage": "discovery",
        "title": "Lead 1475",
        "source": "reddit",
        "history": [{"state": "discovery", "at": "2026-12-01T00:00:00+00:00"}],
    }
    put = AsyncMock(return_value={"ok": True})
    with patch.object(po, "put_item", put), caplog.at_level("INFO", logger="po"):
        result = asyncio.run(po.persist_lead_stage_transition(lead, "qualified"))

    assert put.await_count == 2
    first_call, second_call = put.await_args_list
    assert first_call.args == ("CA#Lead", "lead-1475")
    fields = first_call.kwargs
    assert fields["stage"] == fields["state"] == "qualified"
    assert fields["source"] == "reddit"
    assert fields["title"] == "Lead 1475"

    updated_at = fields["updated_at"]
    parsed = datetime.fromisoformat(updated_at)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() is not None

    history = fields["history"]
    assert len(history) == 2
    assert history[0] == lead["history"][0]
    transition = history[-1]
    assert transition["state"] == "qualified"
    assert transition["at"] == updated_at
    assert transition["old_stage"] == "discovery"
    assert transition["new_stage"] == "qualified"
    assert transition["from"] == "discovery"
    assert transition["to"] == "qualified"
    assert transition["from_stage"] == "discovery"
    assert transition["to_stage"] == "qualified"
    assert transition["previous_stage"] == "discovery"
    assert second_call.args == first_call.args
    assert second_call.kwargs == fields

    assert result["history_recorded"] is True
    assert result["put_result"] == {"ok": True}
    assert result["stage"] == "qualified"
    assert "stage transition discovery -> qualified" in caplog.text


def test_lead_stage_transition_history_write_failure_is_fail_soft(caplog):
    lead = {"id": "lead-1475", "state": "discovery", "title": "Lead 1475"}
    put = AsyncMock(side_effect=[{"ok": True}, RuntimeError("history write failed")])
    with patch.object(po, "put_item", put), caplog.at_level("INFO", logger="po"):
        result = asyncio.run(po.persist_lead_stage_transition(lead, "contacted"))

    assert put.await_count == 2
    first_call = put.await_args_list[0]
    assert first_call.args == ("CA#Lead", "lead-1475")
    fields = first_call.kwargs
    assert datetime.fromisoformat(fields["updated_at"]).tzinfo is not None

    assert result["stage"] == result["state"] == "contacted"
    assert result["history_recorded"] is False
    assert result["put_result"] == {"ok": True}
    history = result["history"]
    assert len(history) == 1
    transition = history[-1]
    assert transition["old_stage"] == "discovery"
    assert transition["new_stage"] == "contacted"
    assert transition["at"] == fields["updated_at"]

    assert "failed to record stage transition history" in caplog.text
    assert "history write failed" in caplog.text
    assert "stage transition discovery -> contacted" in caplog.text


def test_patch_lead_new_stage_persists_to_clio_with_iso_updated_at(monkeypatch):
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    lead = {"id": "lead-1482", "title": "Lead 1482", "source": "reddit"}
    client = MagicMock()
    client.get = AsyncMock(
        return_value=MagicMock(
            status_code=200, json=lambda: {**lead, "state": "discovery"}
        )
    )
    client.patch = AsyncMock(
        return_value=MagicMock(
            status_code=200, json=lambda: {**lead, "state": "qualified"}
        )
    )
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    put = AsyncMock(return_value={"ok": True})
    with (
        patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
        patch.object(po, "put_item", put),
    ):
        response = asyncio.run(
            main.update_lead_state("lead-1482", {"stage": "qualified"})
        )

    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["stage"] == body["state"] == "qualified"
    assert put.await_count == 2
    first, second = put.await_args_list
    assert first.args == ("CA#Lead", "lead-1482")
    fields = first.kwargs
    assert fields["stage"] == fields["state"] == "qualified"
    updated_at = fields["updated_at"]
    assert datetime.fromisoformat(updated_at).tzinfo is not None
    transition = fields["history"][-1]
    assert transition["old_stage"] == "discovery"
    assert transition["new_stage"] == "qualified"
    assert transition["at"] == updated_at
    assert second.args == ("CA#Lead", "lead-1482")


def test_patch_lead_stage_transition_history_write_failure_is_fail_soft(
    monkeypatch, caplog
):
    """Keep the stage update successful when the history write fails."""
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    lead = {"id": "lead-1488", "title": "Lead 1488", "source": "reddit"}
    client = MagicMock()
    client.get = AsyncMock(
        return_value=MagicMock(
            status_code=200, json=lambda: {**lead, "state": "discovery"}
        )
    )
    client.patch = AsyncMock(
        return_value=MagicMock(
            status_code=200, json=lambda: {**lead, "state": "qualified"}
        )
    )
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    put = AsyncMock(side_effect=[{"ok": True}, RuntimeError("history write failed")])
    with (
        patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
        patch.object(po, "put_item", put),
        caplog.at_level("WARNING", logger="po"),
    ):
        response = asyncio.run(
            main.update_lead_state("lead-1488", {"stage": "qualified"})
        )

    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["stage"] == body["state"] == "qualified"
    assert put.await_count == 2
    assert body["history_recorded"] is False
    assert "failed to record stage transition history" in caplog.text
