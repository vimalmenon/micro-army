"""Background job runner for blog post jobs."""

import asyncio

from athena_client import UpstreamError
from blog_jobs import get_job, update_job
from blog_writer import generate_blog_metadata, generate_blog_outline, generate_blog_post
from search_client import search


async def run_job(job_id: str) -> None:
    job = await get_job(job_id)
    if job is None:
        return
    try:
        await update_job(job_id, status="researching")
        sources = await search(job["topic"])
        await update_job(job_id, sources=sources, status="outlining")
        outline = await generate_blog_outline(job["topic"], job.get("scope", ""), sources)
        await update_job(job_id, outline=outline, status="writing")
        post = await generate_blog_post(
            job["topic"],
            job.get("scope", ""),
            outline,
            sources,
            audience=job.get("audience", "general"),
            length=job.get("length", "800-1200 words"),
            tone=job.get("tone", "professional"),
        )
        await update_job(job_id, post=post, status="finalizing")
        metadata = await generate_blog_metadata(job["topic"], outline, sources)
        await update_job(job_id, metadata=metadata, status="ready")
    except UpstreamError as exc:
        await update_job(job_id, status="failed", error=str(exc))


def start_job(job_id: str) -> None:
    asyncio.create_task(run_job(job_id))
