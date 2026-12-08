"""Tests for the script job runner."""

import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from jobs import create_job, get_job
from runner import run_job


class TestRunJob:
    def test_transitions_to_ready(self):
        job = asyncio.run(create_job("topic", ["focus"], audience="g", length="l", tone="t"))
        with (
            patch(
                "runner.search",
                new=AsyncMock(return_value=[{"title": "A", "url": "u", "content": "c"}]),
            ) as search_mock,
            patch("runner.generate_outline", new=AsyncMock(return_value=[{"title": "S"}])) as outline_mock,
            patch("runner.generate_script_text", new=AsyncMock(return_value="script")) as script_mock,
            patch("runner.generate_metadata", new=AsyncMock(return_value={"titles": ["x"]})) as meta_mock,
        ):
            asyncio.run(run_job(job["id"]))

        final = asyncio.run(get_job(job["id"]))
        assert final["status"] == "ready"
        assert final["script"] == "script"
        assert final["metadata"] == {"titles": ["x"]}
        search_mock.assert_called_once()
        outline_mock.assert_called_once()
        script_mock.assert_called_once()
        meta_mock.assert_called_once()

    def test_failed_on_upstream_error(self):
        job = asyncio.run(create_job("topic", []))
        with patch("runner.search", new=AsyncMock(side_effect=UpstreamError("boom"))):
            asyncio.run(run_job(job["id"]))
        final = asyncio.run(get_job(job["id"]))
        assert final["status"] == "failed"
        assert final["error"] == "boom"
