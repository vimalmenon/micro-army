import asyncio
from unittest.mock import AsyncMock, patch

from rag import _persona_intent, answer


class TestPersonaIntent:
    def test_identity_questions(self):
        assert _persona_intent("Who are you?") == "identity"
        assert _persona_intent("What are you?") == "identity"
        assert _persona_intent("What's your name?") == "identity"

    def test_capability_questions(self):
        assert _persona_intent("What can you do?") == "capabilities"
        assert _persona_intent("How can you help?") == "capabilities"

    def test_greetings(self):
        assert _persona_intent("Hello") == "greeting"
        assert _persona_intent("Good morning") == "greeting"

    def test_thanks(self):
        assert _persona_intent("Thanks") == "thanks"
        assert _persona_intent("Thank you") == "thanks"

    def test_technical_questions_fall_through_to_rag(self):
        assert _persona_intent("How does the contact form work?") is None
        assert _persona_intent("What is Clio connected to?") is None
        assert _persona_intent("hello how do I deploy clio") is None


class TestPersonaAnswers:
    def test_identity_answer(self):
        result = asyncio.run(answer("Who are you?"))

        assert "Sophia" in result["answer"]
        assert result["sources"] == []
        assert result["actions"] == []

    def test_capabilities_answer(self):
        result = asyncio.run(answer("What can you do?"))

        assert "logs" in result["answer"].lower()

    def test_greeting_and_thanks_answers(self):
        greeting = asyncio.run(answer("Hello"))
        thanks = asyncio.run(answer("Thanks"))

        assert "Sophia" in greeting["answer"]
        assert "welcome" in thanks["answer"].lower()

    def test_technical_question_still_uses_rag(self):
        articles = [
            {"id": "clio", "title": "Clio", "content": "content", "tags": []},
        ]
        with (
            patch("rag.search_articles", new=AsyncMock(return_value=articles)),
            patch("rag.generate", new=AsyncMock(return_value="Synth")),
        ):
            result = asyncio.run(answer("What is Clio connected to?"))

        assert result["answer"] == "Synth"
