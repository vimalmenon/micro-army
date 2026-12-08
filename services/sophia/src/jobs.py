"""In-memory job store for YouTube script jobs (single-replica v1)."""

import asyncio
import uuid

_jobs: dict[str, dict] = {}
_lock = asyncio.Lock()

STATUS_PROGRESS = {
    "queued": 0,
    "researching": 20,
    "outlining": 40,
    "writing": 60,
    "finalizing": 80,
    "ready": 100,
    "done": 100,
    "failed": 100,
}


async def create_job(topic: str, focus_points: list[str], **settings) -> dict:
    job_id = uuid.uuid4().hex[:12]
    async with _lock:
        _jobs[job_id] = {
            "id": job_id,
            "topic": topic,
            "focus_points": focus_points,
            "status": "queued",
            "progress": 0,
            "outline": [],
            "script": None,
            "metadata": None,
            "sources": [],
            "error": None,
            **settings,
        }
    return _jobs[job_id]


async def get_job(job_id: str) -> dict | None:
    return _jobs.get(job_id)


async def list_jobs() -> list[dict]:
    return list(_jobs.values())


async def update_job(job_id: str, **fields) -> None:
    async with _lock:
        if job_id in _jobs:
            _jobs[job_id].update(fields)
            if "status" in fields:
                _jobs[job_id]["progress"] = STATUS_PROGRESS.get(fields["status"], 0)


async def delete_job(job_id: str) -> bool:
    async with _lock:
        return _jobs.pop(job_id, None) is not None
