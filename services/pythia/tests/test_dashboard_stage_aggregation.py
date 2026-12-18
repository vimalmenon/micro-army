import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import src.main as pythia_main
import store
from models import ScoredLead, ScoredLeadResponse, StateTransition

LEAD_ID = "com-1272-lead"
SEEN_AT = "2026-12-18T10:00:00+00:00"
INITIAL_STAGE = "discovery"
MOVED_STAGE = "qualified"


def _scored_lead() -> ScoredLead:
    return ScoredLead(
        id=LEAD_ID,
        source="reddit",
        url="https://example.com/com-1272",
        title="Seed lead",
        body="Seed body",
        score=8,
        pain_point="pain",
        fit_reason="fit",
        angle="angle",
        urgency="high",
        state=INITIAL_STAGE,
        seen_at=SEEN_AT,
        history=[StateTransition(state=INITIAL_STAGE, at=SEEN_AT)],
    )


def _as_response(item: dict) -> ScoredLeadResponse:
    return ScoredLeadResponse(
        **{**item, "history": [StateTransition(**entry) for entry in item["history"]]}
    )


def test_dashboard_stage_aggregation_reflects_moved_lead_stage():
    post = AsyncMock(return_value=httpx.Response(200, json={"item": {}}))
    client_cls = MagicMock()
    client_cls.return_value.__aenter__.return_value.post = post

    with patch.object(store.httpx, "AsyncClient", client_cls):
        assert asyncio.run(store.store_lead(_scored_lead())) is True

    seeded = post.await_args.kwargs["json"]
    assert seeded["app"] == store.LEAD_PARTITION == "CA#Lead"
    assert seeded["id"] == LEAD_ID
    assert seeded["state"] == INITIAL_STAGE
    assert post.await_args.args[0].endswith("/vimal/item")
    post.assert_awaited_once()

    persisted = json.loads(json.dumps(seeded))
    with patch.object(
        pythia_main, "list_leads", new=AsyncMock(return_value=[_as_response(persisted)])
    ) as initial_list:
        before = asyncio.run(pythia_main.get_lead_stage_counts())

    assert before["counts"][INITIAL_STAGE] == 1
    assert before["counts"][MOVED_STAGE] == 0
    assert before["total"] == 1
    initial_list.assert_awaited_once_with(limit=1000, raise_on_error=True)

    async def _apply_put(payload):
        values = payload["expression_attr_values"]
        names = payload["expression_attr_names"]
        persisted[names["#st"]] = values[":s"]
        persisted[names["#hist"]] = json.loads(values[":h"])
        return True

    get_lead = AsyncMock(return_value=_as_response(persisted))
    put_item = AsyncMock(side_effect=_apply_put)
    with patch.object(store, "get_lead", get_lead), patch.object(
        store, "put_item", put_item
    ):
        moved = asyncio.run(store.update_lead_state(LEAD_ID, MOVED_STAGE))

    assert moved is True
    get_lead.assert_awaited_once_with(LEAD_ID)
    put_item.assert_awaited_once()
    assert persisted["state"] == MOVED_STAGE
    assert [entry["state"] for entry in persisted["history"]] == [
        INITIAL_STAGE,
        MOVED_STAGE,
    ]

    list_after = AsyncMock(return_value=[_as_response(persisted)])
    with patch.object(pythia_main, "list_leads", new=list_after):
        after = asyncio.run(pythia_main.get_lead_stage_counts())

    assert after["total"] == 1
    assert after["counts"][MOVED_STAGE] == 1
    assert after["counts"][INITIAL_STAGE] == 0
    assert after["counts"] == {
        "discovery": 0,
        "contacted": 0,
        "qualified": 1,
        "won": 0,
        "not_interested": 0,
    }
    list_after.assert_awaited_once_with(limit=1000, raise_on_error=True)
