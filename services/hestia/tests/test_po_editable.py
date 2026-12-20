"""Tests for COM-189: read-only enforcement on Done/Cancelled stories."""

import asyncio
import json
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import po
import pytest
from athena_client import UpstreamError
from po import _ensure_editable, pick_story, set_priority
from src import main


def test_ensure_editable_raises_when_done():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Done"}
        ),
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(_ensure_editable("COM-1"))


def test_ensure_editable_raises_when_canceled():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Canceled"}
        ),
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(_ensure_editable("COM-1"))


def test_ensure_editable_passes_when_active():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Todo"}
        ),
    ) as g:
        story = asyncio.run(_ensure_editable("COM-1"))
    assert story["state"] == "Todo"
    g.assert_awaited_once_with("COM-1")


def test_pick_story_rejects_done():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Done"}
        ),
    ), patch("po.update_state", new=AsyncMock()) as upd:
        with pytest.raises(UpstreamError):
            asyncio.run(pick_story("COM-1"))
    upd.assert_not_awaited()


def test_set_priority_rejects_done():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Done"}
        ),
    ), patch("po.update_priority", new=AsyncMock()) as upd:
        with pytest.raises(UpstreamError):
            asyncio.run(set_priority("COM-1", 2))
    upd.assert_not_awaited()


def test_pick_story_allows_active():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Backlog"}
        ),
    ), patch(
        "po.update_state",
        new=AsyncMock(return_value={"identifier": "COM-1", "state": "Ready"}),
    ) as upd, patch(
        "po._require_ready", new=AsyncMock()
    ):
        result = asyncio.run(pick_story("COM-1"))
    assert result["state"] == "Ready"
    upd.assert_awaited_once_with("COM-1", "Ready")


def _lead_upstream(status: int = 200, current=None, updated=None):
    """Build a mocked httpx.AsyncClient whose GET returns the current lead."""
    client = MagicMock()
    client.get = AsyncMock(
        return_value=MagicMock(
            status_code=200,
            json=lambda: current
            or {
                "id": "lead-1",
                "state": "discovery",
                "stage": "discovery",
                "title": "Lead 1",
                "source": "reddit",
            },
        )
    )
    client.patch = AsyncMock(
        return_value=MagicMock(
            status_code=status,
            json=lambda: updated
            or {
                "success": True,
                "lead_id": "lead-1",
                "state": "qualified",
            },
        )
    )
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    return client


def test_patch_lead_stage_update_persists_to_clio_and_records_transition_history(
    monkeypatch,
):
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    client = _lead_upstream()
    clio_put = AsyncMock(return_value={"app": "CA#Lead", "id": "lead-1"})

    with (
        patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
        patch.object(po, "put_item", clio_put),
    ):
        response = asyncio.run(main.update_lead_state("lead-1", {"stage": "qualified"}))

    client.get.assert_awaited_once_with("http://pythia.test/leads/lead-1", headers={})
    client.patch.assert_awaited_once_with(
        "http://pythia.test/leads/lead-1", json={"stage": "qualified"}, headers={}
    )
    assert clio_put.await_count == 2
    for call in clio_put.await_args_list:
        assert call.args == ("CA#Lead", "lead-1")
        fields = call.kwargs
        assert fields["stage"] == fields["state"] == "qualified"
        assert fields["title"] == "Lead 1"
        assert fields["source"] == "reddit"
        assert datetime.fromisoformat(fields["updated_at"]).utcoffset() is not None
        history = fields["history"]
        assert len(history) == 1
        transition = history[-1]
        assert transition["state"] == "qualified"
        assert transition["at"] == fields["updated_at"]
        assert transition["from"] == transition["old_stage"] == "discovery"
        assert transition["to"] == transition["new_stage"] == "qualified"

    assert response.status_code == 200
    body = json.loads(response.body)
    assert body["stage"] == body["state"] == "qualified"
    assert body["history_recorded"] is True
    assert body["history"][-1] == clio_put.await_args_list[0].kwargs["history"][-1]


def test_patch_lead_stage_error_path_returns_fail_soft_when_clio_rejects_write(
    monkeypatch, caplog
):
    monkeypatch.setattr(main.settings, "pythia_svc_url", "http://pythia.test")
    client = _lead_upstream()
    clio_put = AsyncMock(side_effect=RuntimeError("clio write rejected"))

    with caplog.at_level("WARNING", logger=main.logger.name):
        with (
            patch.object(main.httpx, "AsyncClient", MagicMock(return_value=client)),
            patch.object(po, "put_item", clio_put),
        ):
            response = asyncio.run(
                main.update_lead_state("lead-1", {"stage": "qualified"})
            )

    client.patch.assert_awaited_once()
    clio_put.assert_awaited_once()
    assert response.status_code == 200
    body = json.loads(response.body)
    assert body == {
        "success": True,
        "lead_id": "lead-1",
        "state": "qualified",
        "history_recorded": False,
    }
    assert (
        "failed to persist stage transition for lead lead-1: clio write rejected"
        in caplog.text
    )


def test_persist_lead_stage_transition_error_path_raises_when_clio_rejects_write():
    lead = {"id": "lead-1", "state": "discovery", "stage": "discovery"}
    clio_put = AsyncMock(side_effect=RuntimeError("clio write rejected"))

    with patch.object(po, "put_item", clio_put):
        with pytest.raises(RuntimeError, match="clio write rejected"):
            asyncio.run(po.persist_lead_stage_transition(lead, "qualified"))

    clio_put.assert_awaited_once()


def test_non_editable_stage_update_rejected_via_ensure_editable_without_clio_write():
    done_story = {"identifier": "COM-1", "title": "Done story", "state": "Done"}
    clio_put = AsyncMock(return_value={"ok": True})
    update_state = AsyncMock()
    ensure_editable = AsyncMock(wraps=po._ensure_editable)

    with (
        patch("po.get_issue", new=AsyncMock(return_value=done_story)),
        patch.object(po, "_ensure_editable", new=ensure_editable),
        patch.object(po, "put_item", clio_put),
        patch.object(po, "update_state", new=update_state),
        pytest.raises(UpstreamError, match="story COM-1 is Done; not editable"),
    ):
        asyncio.run(po.transition_story("COM-1", "Ready"))

    ensure_editable.assert_awaited_once_with("COM-1")
    clio_put.assert_not_awaited()
    clio_put.assert_not_called()
    update_state.assert_not_awaited()
    update_state.assert_not_called()
