"""Log RAG orchestration — query Loki, build context, generate a grounded answer."""

import logging

from config import settings
from loki_client import query_logs
from logql import build_logql
from pythia_client import generate

logger = logging.getLogger(__name__)

NO_LOGS_ANSWER = "I couldn't find any matching log lines for that question."


async def answer_logs(question: str) -> dict:
    """Answer a question grounded in cluster logs from Loki.

    Returns {"answer": str, "sources": [{"id": ..., "title": ...}, ...]}.
    """
    logql = build_logql(question)
    lines = await query_logs(logql, settings.log_limit)

    if not lines:
        return {
            "answer": NO_LOGS_ANSWER,
            "sources": [{"id": logql, "title": "Loki (0 lines)"}],
        }

    context = "\n".join(lines)
    answer_text = await generate(question, context)

    sources = [{"id": logql, "title": f"Loki ({len(lines)} lines)"}]
    return {"answer": answer_text, "sources": sources}
