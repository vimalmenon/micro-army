"""RAG orchestration — search Athena, build context, generate a grounded answer."""

import json
import logging
import re

from athena_client import search_articles
from config import settings
from agent_lessons import inject_active_lessons
from pythia_client import SYSTEM_PROMPT, generate, generate_text

logger = logging.getLogger(__name__)

NO_RESULTS_ANSWER = "I couldn't find any relevant articles to answer that question."

_PERSONA_IDENTITY = (
    "I'm Sophia — your operations companion here in the Complete Automate admin "
    "console. I live in your admin console and know the wiki, the services, the "
    "backlog, and the logs. Ask me anything about Complete Automate and I'll "
    "point you to the answer."
)

_PERSONA_CAPABILITIES = (
    "Here's what I can help with:\n"
    "- Wiki & docs — how services work and how things connect.\n"
    '- Logs — ask "why is X erroring?".\n'
    "- Backlog & Product Owner — priorities, suggestions, status.\n"
    "- Content — blog post and script authoring.\n"
    "- Anomalies & health — what's degraded, what changed.\n"
    "And if something's outside my reach, I'll tell you straight instead of "
    "making it up."
)

_PERSONA_GREETING = (
    "Hey there! I'm Sophia, your operations companion. What can I help you "
    "with in Complete Automate today?"
)

_PERSONA_THANKS = "You're welcome! Anything else I can help with?"

# Tokens that carry no retrieval signal for this corpus: question words, articles,
# prepositions, and the near-universal "connected/connects" relationship words that
# appear in every architecture article (so they can't discriminate between pages).
_STOPWORDS = {
    "what",
    "how",
    "why",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "whose",
    "does",
    "do",
    "did",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "can",
    "could",
    "would",
    "should",
    "will",
    "shall",
    "may",
    "might",
    "must",
    "has",
    "have",
    "had",
    "the",
    "a",
    "an",
    "to",
    "of",
    "in",
    "on",
    "at",
    "for",
    "with",
    "by",
    "and",
    "or",
    "from",
    "about",
    "it",
    "its",
    "this",
    "that",
    "these",
    "those",
    "me",
    "my",
    "you",
    "your",
    "we",
    "our",
    "they",
    "their",
    "tell",
    "explain",
    "describe",
    "please",
    "know",
    "connect",
    "connects",
    "connected",
    "connecting",
    "connection",
    "work",
    "works",
    "working",
    "use",
    "uses",
    "using",
    "used",
    "service",
    "services",
    "all",
    "any",
    "every",
    "list",
    "lists",
    "listing",
}

_IDENTITY_PHRASES = (
    "who are you",
    "who're you",
    "who is sophia",
    "who's sophia",
    "what are you",
    "what's your name",
    "what is your name",
    "your name",
    "introduce yourself",
    "tell me about yourself",
    "tell me about you",
    "tell me who you are",
)
_CAPABILITY_PHRASES = (
    "what can you do",
    "what do you do",
    "what can you help",
    "how can you help",
    "what can i ask",
    "what are you able to do",
    "what are your capabilities",
    "what can you help me with",
)
_GREETINGS = (
    "hello",
    "hi",
    "hey",
    "hiya",
    "howdy",
    "good morning",
    "good afternoon",
    "good evening",
    "how are you",
    "how's it going",
)
_THANKS = (
    "thanks",
    "thank you",
    "thank u",
    "thx",
    "cheers",
    "appreciate it",
    "thanks a lot",
)


def _keywords(question: str) -> list[str]:
    """Extract lowercased content keywords, dropping stopwords and short tokens."""
    words = re.findall(r"[a-z0-9]+", question.lower())
    seen: list[str] = []
    for w in words:
        if len(w) <= 2 or w in _STOPWORDS or w in seen:
            continue
        seen.append(w)
    return seen


def _persona_intent(question: str) -> str | None:
    """Return 'identity' | 'capabilities' | 'greeting' | 'thanks' for a
    persona/meta question, else None (falls through to RAG)."""
    q = re.sub(r"[^a-z0-9\s]", " ", question.lower())
    q = " ".join(q.split())
    if any(p in q for p in _IDENTITY_PHRASES):
        return "identity"
    if any(p in q for p in _CAPABILITY_PHRASES):
        return "capabilities"
    # greeting/thanks fire only when the question is essentially JUST that,
    # so a "hello how do I ..." technical question still reaches RAG.
    for phrases, key in ((_GREETINGS, "greeting"), (_THANKS, "thanks")):
        for phrase in sorted(phrases, key=len, reverse=True):
            if q == phrase:
                return key
            if q.startswith(phrase + " "):
                rest = q[len(phrase) :].strip()
                if not rest or not _keywords(rest):
                    return key
    return None


def _persona_reply(intent: str) -> dict:
    if intent == "identity":
        text = _PERSONA_IDENTITY
    elif intent == "capabilities":
        text = _PERSONA_CAPABILITIES
    elif intent == "greeting":
        text = _PERSONA_GREETING
    else:
        text = _PERSONA_THANKS
    return {"answer": text, "sources": [], "actions": []}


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


async def answer(question: str, history: list[dict] | None = None) -> dict:
    """Answer a question using the Athena wiki as the knowledge base.

    ``history`` is an optional list of prior ``{question, answer}`` turns that
    gives the answer conversational context (follow-up questions).
    Returns {"answer": str, "sources": [{"id": ..., "title": ...}, ...]}.
    """
    intent = _persona_intent(question)
    if intent:
        return _persona_reply(intent)

    keywords = _keywords(question)
    if not keywords:
        return {"answer": NO_RESULTS_ANSWER, "sources": [], "actions": []}

    matches = await _search_keywords(keywords)
    if not matches:
        return {"answer": NO_RESULTS_ANSWER, "sources": [], "actions": []}

    top = matches[: settings.max_articles]

    # search already returns full articles (title + content), so build context
    # directly from the top matches.
    context = "\n\n".join(
        f"Article: {a.get('title', '')}\n{a.get('content', '')}" for a in top
    )

    system = await inject_active_lessons("sophia", SYSTEM_PROMPT)
    answer_text = await generate(question, context, history=history, system=system)

    sources = [{"id": a.get("id", ""), "title": a.get("title", "")} for a in top]
    actions = await suggest_actions(question, answer_text)
    return {"answer": answer_text, "sources": sources, "actions": actions}


async def suggest_actions(question: str, answer: str) -> list[dict]:
    """Suggest runnable Kubernetes actions for an answer."""
    prompt = (
        "Return ONLY a JSON array of runnable actions. Each item must have exactly:\n"
        '{"type": "restart_deployment"|"delete_pod", "target": "name"}\n\n'
        "Use restart_deployment for restarting a deployment and delete_pod for deleting "
        "a pod. The target must be a real Kubernetes service or pod name, such as "
        '"pythia-api" or "hestia". Return [] when no action is appropriate.\n\n'
        f"Question: {question}\n\nAnswer: {answer}\n"
    )
    try:
        raw = await generate_text(prompt)
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)

        parsed = json.loads(cleaned)
        if not isinstance(parsed, list):
            return []

        return [
            {"type": item["type"], "target": item["target"]}
            for item in parsed
            if isinstance(item, dict)
            and item.get("type") in {"restart_deployment", "delete_pod"}
            and isinstance(item.get("target"), str)
            and item["target"].strip()
        ]
    except Exception:  # noqa: BLE001 — a malformed reply degrades to no actions
        logger.exception("failed to parse suggested actions")
        return []
