import asyncio
import inspect
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from models import StageCount, StageCountsResponse
from src import leads


def test_build_stage_counts_is_module_level_typed_and_documented():
    assert callable(leads.build_stage_counts)
    assert inspect.iscoroutinefunction(leads.build_stage_counts)
    assert leads.build_stage_counts.__doc__
    signature = inspect.signature(leads.build_stage_counts)
    assert "StageCountsResponse" in str(signature.return_annotation)
    assert signature.parameters["limit"].annotation is not inspect.Parameter.empty


def test_build_stage_counts_empty_store_returns_empty_list_and_zero_total():
    list_leads_mock = AsyncMock(return_value=[])
    with patch("src.leads.list_leads", new=list_leads_mock):
        result = asyncio.run(leads.build_stage_counts())

    assert isinstance(result, StageCountsResponse)
    assert result.stages == []
    assert result.total == 0
    assert result.model_dump() == {"stages": [], "total": 0}
    list_leads_mock.assert_awaited_once_with(limit=1000, raise_on_error=True)


def test_build_stage_counts_aggregates_populated_stages_and_total():
    leads_list = [
        SimpleNamespace(state="discovery"),
        SimpleNamespace(state="discovery"),
        SimpleNamespace(state="qualified"),
        SimpleNamespace(state="won"),
        SimpleNamespace(state="not_interested"),
        SimpleNamespace(),
    ]
    list_leads_mock = AsyncMock(return_value=leads_list)
    with patch("src.leads.list_leads", new=list_leads_mock):
        result = asyncio.run(leads.build_stage_counts(limit=25))

    assert isinstance(result, StageCountsResponse)
    assert result.model_dump() == {
        "stages": [
            {"stage": "discovery", "count": 3},
            {"stage": "qualified", "count": 1},
            {"stage": "won", "count": 1},
            {"stage": "not_interested", "count": 1},
        ],
        "total": 6,
    }
    assert all(isinstance(item, StageCount) for item in result.stages)
    list_leads_mock.assert_awaited_once_with(limit=25, raise_on_error=True)


def test_build_stage_counts_logs_error_and_returns_empty_aggregation_on_clio_failure(caplog):
    list_leads_mock = AsyncMock(side_effect=RuntimeError("clio unavailable"))
    with patch("src.leads.list_leads", new=list_leads_mock), caplog.at_level(
        logging.ERROR, logger="src.leads"
    ):
        result = asyncio.run(leads.build_stage_counts())

    assert isinstance(result, StageCountsResponse)
    assert result.stages == [] and result.total == 0
    assert result.model_dump() == {"stages": [], "total": 0}
    list_leads_mock.assert_awaited_once_with(limit=1000, raise_on_error=True)
    assert any(
        rec.name in ("leads", "src.leads")
        and rec.levelno == logging.ERROR
        and "clio unavailable" in rec.getMessage()
        and "Failed to build stage counts" in rec.getMessage()
        for rec in caplog.records
    )


def test_stage_counts_response_rejects_invalid_sample_payload():
    with pytest.raises(ValidationError):
        StageCountsResponse(stages=[{"stage": "discovery", "count": "not-a-number"}])

    with pytest.raises(ValidationError):
        StageCountsResponse(stages="discovery")

    assert StageCountsResponse(
        stages=[{"stage": "discovery", "count": 2}], total=2
    ).model_dump() == {
        "stages": [{"stage": "discovery", "count": 2}],
        "total": 2,
    }
