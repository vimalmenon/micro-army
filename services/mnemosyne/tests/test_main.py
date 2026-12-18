import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
import models
from fastapi.testclient import TestClient


def test_build_compliance_report_populated_counts_uses_asyncmock_clio():
    items = [
        {"app": "story", "id": "S-1", "acceptance_criteria": "", "parent": None},
        {"app": "story", "id": "S-2", "acceptance_criteria": "", "parent": "MAIN"},
        {
            "app": "story",
            "id": "MAIN",
            "acceptance_criteria": "Has criteria",
            "parent": None,
            "main_story": True,
        },
    ]
    query = AsyncMock(return_value=items)

    with patch.object(main, "query_items", new=query):
        report = asyncio.run(main.build_compliance_report())

    query.assert_awaited_once_with(main.STORY_APP)
    assert isinstance(report, models.ComplianceReport)
    assert report.missing_acceptance_criteria == 2
    assert report.unparented_stories == 1


def test_compliance_endpoint_returns_200_zero_violations_without_pytest_asyncio(client):
    query = AsyncMock(return_value=[])

    with patch.object(main, "query_items", new=query):
        resp = client.get("/compliance")
        assert resp.status_code == 200
        assert resp.json() == {
            "missing_acceptance_criteria": 0,
            "unparented_stories": 0,
        }
        report = asyncio.run(main.compliance())

    assert report == models.ComplianceReport(
        missing_acceptance_criteria=0, unparented_stories=0
    )
    assert query.await_count == 2


def test_compliance_upstream_clio_failure_path(client, caplog):
    caplog.set_level(logging.ERROR, logger="main")
    query = AsyncMock(side_effect=RuntimeError("clio down"))
    expected = models.ComplianceReport(
        missing_acceptance_criteria=0, unparented_stories=0
    )

    with patch.object(main, "query_items", new=query):
        assert asyncio.run(main.build_compliance_report()) == expected
        assert asyncio.run(main.compliance()) == expected

        with TestClient(main.app, raise_server_exceptions=False) as bare:
            resp = bare.get("/compliance")

    assert resp.status_code == 200
    assert resp.json() == {
        "missing_acceptance_criteria": 0,
        "unparented_stories": 0,
    }
    assert any(
        record.name == "main"
        and record.levelno == logging.ERROR
        and "failed to query Clio stories for compliance report: clio down"
        in record.getMessage()
        for record in caplog.records
    )
