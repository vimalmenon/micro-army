import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import po
import pytest


def test_persist_lead_stage_transition_writes_lead_and_history_with_iso_updated_at(
    caplog,
):
    lead = {
        "id": "lead-99",
        "state": "discovery",
        "source": "reddit",
        "history": [{"state": "discovery", "at": "2026-12-01T00:00:00+00:00"}],
    }
    stored = {"app": "CA#Lead", "id": "lead-99"}
    put = AsyncMock(return_value=stored)
    with patch.object(po, "put_item", put), caplog.at_level("INFO", logger="po"):
        result = asyncio.run(po.persist_lead_stage_transition(lead, "qualified"))

    assert put.await_count == 2
    first, second = put.await_args_list
    assert first.args == ("CA#Lead", "lead-99")
    fields = first.kwargs
    assert fields["stage"] == fields["state"] == "qualified"
    assert fields["source"] == "reddit"
    assert datetime.fromisoformat(fields["updated_at"]).utcoffset() is not None
    history = fields["history"]
    assert len(history) == 2
    assert history[:-1] == lead["history"]
    assert history[-1] == {
        "state": "qualified",
        "at": fields["updated_at"],
        "from": "discovery",
        "to": "qualified",
        "from_stage": "discovery",
        "to_stage": "qualified",
        "old_stage": "discovery",
        "new_stage": "qualified",
        "previous_stage": "discovery",
    }
    assert second.args == first.args
    assert second.kwargs == fields
    assert result["history_recorded"] is True
    assert result["put_result"] == stored
    assert "stage transition discovery -> qualified" in caplog.text


def test_history_write_failure_is_fail_soft(caplog):
    lead = {"id": "lead-99", "state": "discovery"}
    put = AsyncMock(side_effect=[{"ok": True}, RuntimeError("history down")])
    with patch.object(po, "put_item", put), caplog.at_level("INFO", logger="po"):
        result = asyncio.run(po.persist_lead_stage_transition(lead, "contacted"))

    assert result["stage"] == "contacted"
    assert result["history_recorded"] is False
    assert "failed to record stage transition history" in caplog.text
    assert "history down" in caplog.text
    assert "stage transition discovery -> contacted" in caplog.text
    assert put.await_count == 2


def test_uses_lead_app_and_lead_id_alias():
    lead = {"lead_id": "lead-7", "app": "custom-app", "stage": "won"}
    put = AsyncMock(return_value={})
    with patch.object(po, "put_item", put):
        result = asyncio.run(po.persist_lead_stage_transition(lead, "contacted"))

    assert put.await_args_list[0].args == ("custom-app", "lead-7")
    assert result["history"][-1]["from"] == "won"


def test_missing_lead_id_raises():
    with pytest.raises(ValueError, match="lead id is required"):
        asyncio.run(po.persist_lead_stage_transition({}, "won"))
