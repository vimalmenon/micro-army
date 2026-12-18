import asyncio
import inspect
from unittest.mock import AsyncMock, patch

import main
from models import ComplianceReport


def test_compliance_route_registered_as_async_get_handler():
    routes = [
        route
        for route in main.app.routes
        if getattr(route, "path", None) == "/compliance"
    ]

    assert len(routes) == 1
    assert "GET" in routes[0].methods
    assert routes[0].endpoint is main.compliance
    assert inspect.iscoroutinefunction(main.compliance)


def test_get_compliance_returns_200_with_report_json(client):
    report = ComplianceReport(missing_acceptance_criteria=2, unparented_stories=1)
    builder = AsyncMock(return_value=report)

    with patch.object(main, "build_compliance_report", new=builder):
        resp = client.get("/compliance")

    assert resp.status_code == 200
    assert resp.json() == {
        "missing_acceptance_criteria": 2,
        "unparented_stories": 1,
    }
    builder.assert_awaited_once()


def test_compliance_handler_delegates_to_build_compliance_report():
    report = ComplianceReport(missing_acceptance_criteria=0, unparented_stories=0)
    builder = AsyncMock(return_value=report)

    with patch.object(main, "build_compliance_report", new=builder):
        result = asyncio.run(main.compliance())

    assert result is report
    builder.assert_awaited_once()
