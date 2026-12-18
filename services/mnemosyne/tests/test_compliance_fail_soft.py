import asyncio
import logging
from unittest.mock import AsyncMock, patch

import httpx
import main
import models
import pytest


def test_build_compliance_report_logs_error_and_returns_zero_counts_on_clio_exception(
    caplog,
):
    query = AsyncMock(side_effect=RuntimeError("clio down"))
    with patch.object(main, "query_items", new=query), caplog.at_level(
        logging.ERROR, logger="main"
    ):
        report = asyncio.run(main.build_compliance_report())

    assert report == models.ComplianceReport(
        missing_acceptance_criteria=0, unparented_stories=0
    )
    query.assert_awaited_once_with(main.STORY_APP)
    assert any(
        record.name == "main"
        and record.levelno == logging.ERROR
        and "failed to query Clio stories for compliance report: clio down"
        in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("error_type", [RuntimeError, TimeoutError, httpx.ConnectError])
def test_get_compliance_returns_200_zero_counts_when_clio_raises(
    client, caplog, error_type
):
    query = AsyncMock(side_effect=error_type("clio down"))
    with patch.object(main, "query_items", new=query), caplog.at_level(
        logging.ERROR, logger="main"
    ):
        response = client.get("/compliance")

    assert response.status_code == 200
    assert response.json() == {
        "missing_acceptance_criteria": 0,
        "unparented_stories": 0,
    }
    assert any(
        record.name == "main"
        and record.levelno == logging.ERROR
        and "clio down" in record.getMessage()
        for record in caplog.records
    )
