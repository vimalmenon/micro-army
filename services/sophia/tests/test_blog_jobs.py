"""Tests for the blog job store (blog_jobs.py)."""

import asyncio

from blog_jobs import create_job, delete_job, get_job, list_jobs, update_job


def test_create_and_get():
    job = asyncio.run(create_job("Topic", "scope"))
    assert job["topic"] == "Topic"
    assert job["scope"] == "scope"
    assert job["status"] == "queued"
    assert job["post"] is None
    assert asyncio.run(get_job(job["id"])) is not None


def test_update_sets_progress():
    job = asyncio.run(create_job("T", ""))
    asyncio.run(update_job(job["id"], status="ready"))
    assert asyncio.run(get_job(job["id"]))["progress"] == 100


def test_delete():
    job = asyncio.run(create_job("T", ""))
    assert asyncio.run(delete_job(job["id"])) is True
    assert asyncio.run(get_job(job["id"])) is None


def test_list():
    asyncio.run(create_job("T", ""))
    assert len(asyncio.run(list_jobs())) >= 1
