import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import po
import pytest
from src import main


def _patch_upstream():
    client = MagicMock()
    client.get = AsyncMock(
        return_value=MagicMock(
            status_code=200,
            json=lambda: {
                "id": "lead-1",
                "state": "discovery",
                "stage": "discovery",
                "title": "Lead 1",
            },
        )
    )
    client.patch = AsyncMock(
        return_value=MagicMock(
            status_code=200,
            json=lambda: {
                "success": True,
                "lead_id": "lead-1",
                "state": "qualified",
            },
        )
    )
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    return client


def test_stage_change_logs_info_on_success(monkeypatch, caplog):
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    client = _patch_upstream()
    persist = AsyncMock(
        return_value={
            "stage": "qualified",
            "state": "qualified",
            "history_recorded": True,
        }
    )

    with caplog.at_level("INFO", logger=main.logger.name):
        with (
            patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
            patch.object(main.po, "persist_lead_stage_transition", persist),
        ):
            response = asyncio.run(
                main.update_lead_state("lead-1", {"stage": "qualified"})
            )

    assert response.status_code == 200
    persist.assert_awaited_once()
    assert any(
        record.levelname == "INFO"
        and "lead lead-1 stage changed discovery -> qualified" in record.getMessage()
        for record in caplog.records
    )


def test_history_write_failure_keeps_clio_persistence_and_patch_success(
    monkeypatch, caplog
):
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    client = _patch_upstream()
    clio_put = AsyncMock(side_effect=[{"ok": True}, RuntimeError("history down")])

    with caplog.at_level("WARNING", logger="po"):
        with (
            patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
            patch.object(po, "put_item", clio_put),
        ):
            response = asyncio.run(
                main.update_lead_state("lead-1", {"stage": "qualified"})
            )

    assert clio_put.await_count == 2
    first_call = clio_put.await_args_list[0]
    assert first_call.args == ("CA#Lead", "lead-1")
    assert first_call.kwargs["stage"] == first_call.kwargs["state"] == "qualified"
    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["stage"] == body["state"] == "qualified"
    assert body["history_recorded"] is False
    assert "failed to record stage transition history" in caplog.text


def test_stage_change_helper_exception_does_not_fail_patch_response(
    monkeypatch, caplog
):
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    client = _patch_upstream()
    persist = AsyncMock(side_effect=RuntimeError("history write failed"))

    with caplog.at_level("WARNING", logger=main.logger.name):
        with (
            patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
            patch.object(main.po, "persist_lead_stage_transition", persist),
        ):
            response = asyncio.run(
                main.update_lead_state("lead-1", {"stage": "qualified"})
            )

    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["state"] == "qualified"
    assert body["history_recorded"] is False
    assert (
        "failed to persist stage transition for lead lead-1: history write failed"
        in caplog.text
    )
