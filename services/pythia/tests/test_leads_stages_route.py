import inspect
import logging
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from models import StageCount, StageCountsResponse
from src import main


def test_leads_stages_route_registered_before_dynamic_lead_route():
    paths = [getattr(route, "path", None) for route in main.app.routes]
    assert "/leads/stages" in paths and paths.index("/leads/stages") < paths.index(
        "/leads/{lead_id}"
    )
    endpoint = next(
        route for route in main.app.routes if getattr(route, "path", None) == "/leads/stages"
    ).endpoint
    assert inspect.iscoroutinefunction(endpoint)
    assert endpoint.__doc__ and "build_stage_counts" in endpoint.__doc__
    assert inspect.signature(endpoint).return_annotation is StageCountsResponse


def test_get_leads_stages_delegates_and_returns_response_model():
    payload = StageCountsResponse(
        stages=[StageCount(stage="discovery", count=2), StageCount(stage="contacted", count=1)],
        total=3,
    )
    mock = AsyncMock(return_value=payload)
    with patch.object(main, "build_stage_counts", mock):
        response = TestClient(main.app).get("/leads/stages", params={"limit": 25})

    assert response.status_code == 200
    assert response.json() == {
        "stages": [{"stage": "discovery", "count": 2}, {"stage": "contacted", "count": 1}],
        "total": 3,
    }
    mock.assert_awaited_once_with(limit=25)


def test_leads_stages_route_degrades_to_empty_aggregation_on_failure(caplog):
    mock = AsyncMock(side_effect=RuntimeError("clio down"))
    with patch.object(main, "build_stage_counts", mock), caplog.at_level(
        logging.ERROR, logger="pythia"
    ):
        response = TestClient(main.app).get("/leads/stages")

    assert response.status_code == 200
    assert response.json() == {"stages": [], "total": 0}
    mock.assert_awaited_once_with(limit=1000)
    assert any(
        rec.levelno == logging.ERROR
        and "Failed to build stage counts" in rec.getMessage()
        and "clio down" in rec.getMessage()
        for rec in caplog.records
    )


def test_middleware_and_metrics_route_intact():
    middleware = {entry.cls for entry in main.app.user_middleware}
    assert {main.MetricsMiddleware, main.CorrelationIdMiddleware} <= middleware
    assert any(
        route.path == "/metrics" and route.include_in_schema is False for route in main.app.routes
    )
    assert TestClient(main.app).get("/metrics").status_code == 200
