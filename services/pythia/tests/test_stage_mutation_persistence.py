"""Stage mutation persistence tests for Pythia lead state updates (COM-1270)."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import store
from models import ScoredLeadResponse, StateTransition

LEAD_ID = "lead-1"
MOVED_TO_STAGE = "qualified"


def _existing_lead() -> ScoredLeadResponse:
    return ScoredLeadResponse(
        id=LEAD_ID,
        source="reddit",
        url="https://example.com/lead-1",
        title="Existing lead",
        score=7,
        pain_point="pain",
        fit_reason="fit",
        angle="angle",
        urgency="high",
        state="discovery",
        seen_at="2026-12-01T00:00:00+00:00",
        history=[StateTransition(state="discovery", at="2026-12-01T00:00:00+00:00")],
    )


def test_stage_mutation_persists_new_stage_and_state_transition_history():
    persisted_items: dict[str, dict] = {}

    async def _apply_put(payload):
        values = payload["expression_attr_values"]
        names = payload["expression_attr_names"]
        item = persisted_items.setdefault(payload["key"]["id"], {})
        item[names["#st"]] = values[":s"]
        item[names["#hist"]] = json.loads(values[":h"])
        return True

    get_lead = AsyncMock(return_value=_existing_lead())
    put_item = AsyncMock(side_effect=_apply_put)

    with patch.object(store, "get_lead", get_lead), patch.object(
        store, "put_item", put_item
    ):
        result = asyncio.run(store.update_lead_state(LEAD_ID, MOVED_TO_STAGE))

    assert result is True
    get_lead.assert_awaited_once_with(LEAD_ID)
    put_item.assert_awaited_once()
    payload = put_item.await_args.args[0]
    assert payload["key"] == {"app": store.LEAD_PARTITION, "id": LEAD_ID}
    assert payload["expression_attr_names"] == {"#st": "state", "#hist": "history"}
    assert payload["expression_attr_values"][":s"] == MOVED_TO_STAGE

    persisted = persisted_items[LEAD_ID]
    assert persisted["state"] == MOVED_TO_STAGE
    history = [StateTransition(**entry) for entry in persisted["history"]]
    assert [entry.state for entry in history] == ["discovery", MOVED_TO_STAGE]
    assert history[-1].at
    assert sum(1 for entry in history if entry.state == MOVED_TO_STAGE) == 1


def test_stage_mutation_returns_false_when_put_item_fails():
    get_lead = AsyncMock(return_value=_existing_lead())
    put_item = AsyncMock(return_value=False)

    with patch.object(store, "get_lead", get_lead), patch.object(
        store, "put_item", put_item
    ):
        result = asyncio.run(store.update_lead_state(LEAD_ID, "won"))

    assert result is False
    put_item.assert_awaited_once()


def test_stage_mutation_not_found_skips_put_item():
    put_item = AsyncMock(return_value=True)

    with patch.object(store, "get_lead", AsyncMock(return_value=None)), patch.object(
        store, "put_item", put_item
    ):
        result = asyncio.run(store.update_lead_state(LEAD_ID, "contacted"))

    assert result is False
    put_item.assert_not_awaited()
