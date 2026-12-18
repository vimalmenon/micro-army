import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import leads
from models import StageCount, StageCountsResponse


def test_build_stage_counts_logs_error_and_returns_empty_on_clio_failure(caplog):
    with (
        patch.object(
            leads, "list_leads", AsyncMock(side_effect=RuntimeError("clio unavailable"))
        ),
        caplog.at_level(logging.ERROR, logger="leads"),
    ):
        result = asyncio.run(leads.build_stage_counts())

    assert isinstance(result, StageCountsResponse)
    assert result.stages == [] and result.total == 0
    assert "Failed to build stage counts" in caplog.text
    assert "clio unavailable" in caplog.text


def test_build_stage_counts_returns_empty_for_no_leads(caplog):
    with patch.object(leads, "list_leads", AsyncMock(return_value=[])):
        result = asyncio.run(leads.build_stage_counts())

    assert result.stages == [] and result.total == 0
    assert not any(
        record.name == "leads" and record.levelno >= logging.ERROR
        for record in caplog.records
    )


def test_build_stage_counts_aggregates_populated_stages():
    rows = [
        SimpleNamespace(state="nurture"),
        SimpleNamespace(state="contacted"),
        SimpleNamespace(state="discovery"),
        SimpleNamespace(state="discovery"),
    ]
    with patch.object(leads, "list_leads", AsyncMock(return_value=rows)) as list_leads:
        result = asyncio.run(leads.build_stage_counts(limit=25))

    list_leads.assert_awaited_once_with(limit=25, raise_on_error=True)
    assert result.stages == [
        StageCount(stage="nurture", count=1),
        StageCount(stage="contacted", count=1),
        StageCount(stage="discovery", count=2),
    ]
    assert result.total == 4
