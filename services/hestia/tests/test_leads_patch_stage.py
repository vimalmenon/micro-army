import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src import main


@pytest.fixture
def upstream(monkeypatch):
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    client = MagicMock()
    client.get = AsyncMock(
        return_value=MagicMock(
            status_code=200,
            json=lambda: {"id": "lead-1", "state": "discovery", "title": "Lead 1"},
        )
    )
    client.patch = AsyncMock(
        return_value=MagicMock(
            status_code=200,
            json=lambda: {"id": "lead-1", "state": "qualified", "priority": "high"},
        )
    )
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    helper = AsyncMock()
    with (
        patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
        patch.object(main.po, "persist_lead_stage_transition", helper),
    ):
        yield client, helper


def test_patch_lead_with_new_stage_calls_persistence_helper(upstream):
    client, helper = upstream
    helper.return_value = {
        "id": "lead-1",
        "state": "qualified",
        "stage": "qualified",
        "history": [{"old_stage": "discovery", "new_stage": "qualified"}],
    }
    request = {"stage": "qualified", "priority": "high"}
    response = asyncio.run(main.update_lead_state("lead-1", request))

    client.get.assert_awaited_once_with("http://pythia.test/leads/lead-1", headers={})
    client.patch.assert_awaited_once_with(
        "http://pythia.test/leads/lead-1", json=request, headers={}
    )
    helper.assert_awaited_once()
    lead, new_stage = helper.await_args.args
    assert lead["id"] == "lead-1"
    assert lead["state"] == "discovery"
    assert lead["stage"] == "discovery"
    assert lead["title"] == "Lead 1"
    assert lead["priority"] == "high"
    assert new_stage == "qualified"
    body = json.loads(response.body)
    assert body["state"] == "qualified"
    assert body["stage"] == "qualified"
    assert body["priority"] == "high"
    assert body["history"][0]["new_stage"] == "qualified"
    assert response.status_code == 200


def test_patch_lead_without_stage_does_not_call_helper_or_get(upstream):
    client, helper = upstream
    client.patch.return_value.json = lambda: {"id": "lead-1", "priority": "low"}

    response = asyncio.run(main.update_lead_state("lead-1", {"priority": "low"}))

    helper.assert_not_awaited()
    client.get.assert_not_awaited()
    assert json.loads(response.body) == {"id": "lead-1", "priority": "low"}
    assert response.status_code == 200


def test_patch_lead_same_stage_does_not_record_transition(upstream):
    client, helper = upstream
    client.get.return_value.json = lambda: {"id": "lead-1", "state": "qualified"}

    response = asyncio.run(main.update_lead_state("lead-1", {"stage": "qualified"}))

    helper.assert_not_awaited()
    assert json.loads(response.body) == client.patch.return_value.json()
    assert response.status_code == 200


@pytest.mark.parametrize("status", [302, 502])
def test_patch_lead_pythia_error_skips_helper(upstream, status):
    client, helper = upstream
    client.patch.return_value.status_code = status
    client.patch.return_value.json = lambda: {"detail": "down"}

    response = asyncio.run(main.update_lead_state("lead-1", {"stage": "qualified"}))

    helper.assert_not_awaited()
    assert response.status_code == status
    assert json.loads(response.body) == {"detail": "down"}
