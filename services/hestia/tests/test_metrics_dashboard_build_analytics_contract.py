import asyncio
import inspect
from unittest.mock import AsyncMock

import metrics_dashboard as md


def test_build_analytics_is_module_level_typed_and_documented():
    build = md.build_analytics
    assert build.__qualname__ == "build_analytics"
    assert build.__module__ == md.__name__
    assert inspect.iscoroutinefunction(build)
    assert "dict" in str(inspect.signature(build).return_annotation)
    docstring = inspect.getdoc(build)
    assert docstring
    for field in ("leads_per_month", "response_time", "portfolio_value"):
        assert field in docstring


def test_build_analytics_no_upstream_data_returns_zero_or_none_defaults(monkeypatch):
    monkeypatch.setattr(md, "query_items", AsyncMock(return_value=[]))
    monkeypatch.setattr(md, "query", AsyncMock(return_value=[]))
    monkeypatch.setattr(md, "get_portfolio", AsyncMock(return_value=None))

    result = asyncio.run(md.build_analytics())

    assert result["leads_per_month"] == []
    assert result["response_time"] is None
    assert result["response_time_ms"] is None
    assert result["portfolio_value"] is None
    assert result["lead_response_time_hours"] is None
    assert result["degraded"] == []
    assert result["generated_at"]
