"""RAG orchestration — search Athena, build context, generate a grounded answer."""

import logging
import re

from athena_client import search_articles
from config import settings
from pythia_client import generate

logger = logging.getLogger(__name__)

NO_RESULTS_ANSWER = "I couldn't find any relevant articles to answer that question."

# Tokens that carry no retrieval signal for this corpus: question words, articles,
# prepositions, and the near-universal "connected/connects" relationship words that
# appear in every architecture article (so they can't discriminate between pages).
_STOPWORDS = {
    "what", "how", "why", "when", "where", "which", "who", "whom", "whose",
    "does", "do", "did", "is", "are", "was", "were", "be", "been", "being",
    "can", "could", "would", "should", "will", "shall", "may", "might", "must",
    "has", "have", "had", "the", "a", "an", "to", "of", "in", "on", "at", "for",
    "with", "by", "and", "or", "from", "about", "it", "its", "this", "that",
    "these", "those", "me", "my", "you", "your", "we", "our", "they", "their",
    "tell", "explain", "describe", "please", "know",
    "connect", "connects", "connected", "connecting", "connection",
    "work", "works", "working", "use", "uses", "using", "used",
    "service", "services", "all", "any", "every", "list", "lists", "listing",
}


def _keywords(question: str) -> list[str]:
    """Extract lowercased content keywords, dropping stopwords and short tokens."""
    words = re.findall(r"[a-z0-9]+", question.lower())
    seen: list[str] = []
    for w in words:
        if len(w) <= 2 or w in _STOPWORDS or w in seen:
            continue
        seen.append(w)
    return seen


async def _search_keywords(keywords: list[str]) -> list[dict]:
    """Search each keyword and merge results, ranked by match count + exact-id match."""
    scored: dict[str, tuple[dict, int]] = {}
    for kw in keywords:
        results = await search_articles(kw, limit=50)
        for result in results:
            aid = result.get("id", "")
            title = (result.get("title") or "").lower()
            bonus = 1 if aid == kw or title.startswith(kw) else 0
            if aid in scored:
                scored[aid] = (scored[aid][0], scored[aid][1] + 1 + bonus)
            else:
                scored[aid] = (result, 1 + bonus)

    ranked = sorted(scored.values(), key=lambda pair: pair[1], reverse=True)
    return [article for article, _ in ranked]


async def answer(question: str) -> dict:
    """Answer a question using the Athena wiki as the knowledge base.

    Returns {"answer": str, "sources": [{"id": ..., "title": ...}, ...]}.
    """
    keywords = _keywords(question)
    if not keywords:
        return {"answer": NO_RESULTS_ANSWER, "sources": []}

    matches = await _search_keywords(keywords)
    if not matches:
        return {"answer": NO_RESULTS_ANSWER, "sources": []}

    top = matches[: settings.max_articles]

    # search already returns full articles (title + content), so build context
    # directly from the top matches.
    context = "\n\n".join(
        f"Article: {a.get('title', '')}\n{a.get('content', '')}" for a in top
    )

    answer_text = await generate(question, context)

    sources = [{"id": a.get("id", ""), "title": a.get("title", "")} for a in top]
    return {"answer": answer_text, "sources": sources}
