import asyncio
import logging
from unittest.mock import patch

import pytest

import main


def test_generate_report_emits_info_after_response_built(caplog):
    with caplog.at_level(logging.INFO, logger="main"):
        response = asyncio.run(main.generate_report([]))
    assert response is not None
    info = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(info) == 1
    assert "Generated report" in info[0].getMessage()


def test_generate_report_does_not_log_info_when_failing_before_response(caplog):
    with (
        patch.object(main, "Report", side_effect=RuntimeError("response build failed")),
        caplog.at_level(logging.INFO, logger="main"),
    ):
        with pytest.raises(RuntimeError, match="response build failed"):
            asyncio.run(main.generate_report([]))
    assert not any(
        r.levelno == logging.INFO and "Generated report" in r.getMessage()
        for r in caplog.records
    )
