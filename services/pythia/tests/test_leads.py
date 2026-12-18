import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from models import StageCount, StageCountResponse
from src import leads


def test_build_stage_counts_is_module_level_typed_and_documented():
    assert callable(leads.build_stage_counts)
    assert inspect.iscoroutinefunction(leads.build_stage_counts)
    assert leads.build_stage_counts.__doc__
    signature = inspect.signature(leads.build_stage_counts)
    assert "StageCountResponse" in str(signature.return_annotation)
    assert signature.parameters["limit"].annotation is not inspect.Parameter.empty


def test_build_stage_counts_empty_store_returns_empty_list_and_zero_total():
    list_leads_mock = AsyncMock(return_value=[])
    with patch("src.leads.list_leads", new=list_leads_mock):
        result = asyncio.run(leads.build_stage_counts())

    assert isinstance(result, StageCountResponse)
    assert result.counts == []
    assert result.total == 0
    assert result.model_dump() == {"counts": [], "total": 0}
    list_leads_mock.assert_awaited_once_with(limit=1000, raise_on_error=True)


def test_build_stage_counts_aggregates_populated_stages_and_total():
    leads_list = [
        SimpleNamespace(state="discovery"),
        SimpleNamespace(state="discovery"),
        SimpleNamespace(state="qualified"),
        SimpleNamespace(state="won"),
        SimpleNamespace(),
    ]
    list_leads_mock = AsyncMock(return_value=leads_list)
    with patch("src.leads.list_leads", new=list_leads_mock):
        result = asyncio.run(leads.build_stage_counts(limit=25))

    assert isinstance(result, StageCountResponse)
    assert result.model_dump() == {
        "counts": [
            {"stage": "discovery", "count": 3},
            {"stage": "qualified", "count": 1},
            {"stage": "won", "count": 1},
        ],
        "total": 5,
    }
    assert all(isinstance(item, StageCount) for item in result.counts)
    assert result.total == 5
    list_leads_mock.assert_awaited_once_with(limit=25, raise_on_error=True)
