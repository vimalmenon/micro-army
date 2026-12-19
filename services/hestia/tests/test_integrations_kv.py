import asyncio
import logging
from unittest.mock import AsyncMock, patch

import integrations


def test_get_integration_state_reads_clio_kv_with_asyncmock():
    get_item = AsyncMock(
        return_value={"id": "slack", "enabled": False, "name": "Slack"}
    )
    with patch.object(integrations, "get_item", get_item):
        state = asyncio.run(integrations.get_integration_state("slack"))
    get_item.assert_awaited_once_with("integrations", "slack")
    assert state["id"] == "slack"
    assert state["enabled"] is False


def test_set_integration_state_persists_and_logs_info(caplog):
    get_item = AsyncMock(return_value={"id": "slack", "name": "Slack"})
    put_item = AsyncMock(return_value={"id": "slack", "enabled": True})
    with (
        patch.object(integrations, "get_item", get_item),
        patch.object(integrations, "put_item", put_item),
        caplog.at_level(logging.INFO, logger="integrations"),
    ):
        state = asyncio.run(
            integrations.set_integration_state("slack", True, actor="alice")
        )
    assert state["id"] == "slack"
    assert state["enabled"] is True
    assert state["updated_by"] == "alice"
    get_item.assert_awaited_once_with("integrations", "slack")
    put_item.assert_awaited_once()
    assert put_item.await_args.args == ("integrations", "slack")
    assert put_item.await_args.kwargs["enabled"] is True
    assert any(
        r.levelno == logging.INFO
        and "slack" in r.getMessage()
        and "enabled=True" in r.getMessage()
        for r in caplog.records
    )


def test_get_integration_state_clio_failure_fails_soft_and_logs_error(caplog):
    get_item = AsyncMock(side_effect=RuntimeError("clio down"))
    with (
        patch.object(integrations, "get_item", get_item),
        caplog.at_level(logging.ERROR, logger="integrations"),
    ):
        state = asyncio.run(integrations.get_integration_state("slack"))
    assert state is None
    assert any(
        r.levelno == logging.ERROR and "clio down" in r.getMessage()
        for r in caplog.records
    )


def test_set_integration_state_clio_failure_fails_soft_and_logs_error(caplog):
    get_item = AsyncMock(return_value={})
    put_item = AsyncMock(side_effect=RuntimeError("clio write down"))
    with (
        patch.object(integrations, "get_item", get_item),
        patch.object(integrations, "put_item", put_item),
        caplog.at_level(logging.ERROR, logger="integrations"),
    ):
        state = asyncio.run(integrations.set_integration_state("slack", False))
    assert state is None
    assert any(
        r.levelno == logging.ERROR and "clio write down" in r.getMessage()
        for r in caplog.records
    )
