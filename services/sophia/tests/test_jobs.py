"""Tests for the in-memory script job store."""

import asyncio

from jobs import create_job, delete_job, get_job, list_jobs, update_job


class TestJobs:
    def test_create_job(self):
        job = asyncio.run(create_job("topic", ["focus"]))
        assert job["id"]
        assert job["topic"] == "topic"
        assert job["focus_points"] == ["focus"]
        assert job["status"] == "queued"
        assert job["progress"] == 0

    def test_update_sets_progress_from_status(self):
        job = asyncio.run(create_job("topic", []))
        asyncio.run(update_job(job["id"], status="writing"))
        assert asyncio.run(get_job(job["id"]))["progress"] == 60

    def test_list_jobs(self):
        j1 = asyncio.run(create_job("a", []))
        j2 = asyncio.run(create_job("b", []))
        ids = {j["id"] for j in asyncio.run(list_jobs())}
        assert j1["id"] in ids and j2["id"] in ids

    def test_get_missing_returns_none(self):
        assert asyncio.run(get_job("nope")) is None

    def test_delete_job(self):
        job = asyncio.run(create_job("topic", []))
        assert asyncio.run(delete_job(job["id"])) is True
        assert asyncio.run(get_job(job["id"])) is None
        assert asyncio.run(delete_job("nope")) is False
