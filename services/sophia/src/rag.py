"""RAG orchestration — search Athena, build context, generate a grounded answer."""

import logging

from athena_client import get_article, search_articles
from config import settings
from pythia_client import generate

logger = logging.getLogger(__name__)

NO_RESULTS_ANSWER = (
    "I couldn't find any relevant articles to answer that question."
)


async def answer(question: str) -> dict:
    """Answer a question using the Athena wiki as the knowledge base.

    Returns {"answer": str, "sources": [{"id": ..., "title": ...}, ...]}.
    """
    results = await search_articles(question, limit=settings.max_articles)

    if not results:
        return {"answer": NO_RESULTS_ANSWER, "sources": []}

    articles = []
    for result in results[: settings.max_articles]:
        article = await get_article(result["id"])
        articles.append(article)

    context = "\n\n".join(
        f"Article: {a['title']}\n{a['content']}" for a in articles
    )

    answer_text = await generate(question, context)

    sources = [{"id": a["id"], "title": a["title"]} for a in articles]
    return {"answer": answer_text, "sources": sources}
