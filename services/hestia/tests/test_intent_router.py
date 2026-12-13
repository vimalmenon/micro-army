import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import intent_router
from athena_client import UpstreamError


def test_keyword_classification():
    assert (
        asyncio.run(intent_router.classify_intent("is pythia up?"))["intent"]
        == "service_status"
    )
    assert (
        asyncio.run(intent_router.classify_intent("what is my portfolio worth"))[
            "intent"
        ]
        == "portfolio"
    )

    with patch(
        "pythia_client.generate_text",
        new=AsyncMock(return_value="general"),
    ):
        result = asyncio.run(intent_router.classify_intent("tell me something"))

    assert result == {"intent": "general", "method": "llm"}


def test_llm_failure_falls_back_to_general():
    with patch(
        "pythia_client.generate_text",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        assert asyncio.run(intent_router.classify_intent("tell me something")) == {
            "intent": "general",
            "method": "fallback",
        }


def test_registry():
    async def fake_handler(message, history=None):
        return {"answer": "handled", "sources": [], "actions": []}

    intent_router.register_intent_handler("focus", fake_handler)
    try:
        item = next(
            item for item in intent_router.list_intents() if item["key"] == "focus"
        )
        assert item["handled"] is True

        for invalid in ("unknown", "general"):
            try:
                intent_router.register_intent_handler(invalid, fake_handler)
                assert False
            except ValueError:
                pass
    finally:
        intent_router.unregister_intent_handler("focus")


def test_route_message_dispatches_registered_handler():
    async def fake_handler(message, history=None):
        return {"answer": "handled", "sources": [], "actions": []}

    intent_router.register_intent_handler("focus", fake_handler)
    try:
        with patch("intent_router.rag_answer", new=AsyncMock()) as rag:
            result = asyncio.run(intent_router.route_message("focus please"))

        assert result["routed_to"] == "focus"
        assert result["answer"] == "handled"
        rag.assert_not_awaited()
    finally:
        intent_router.unregister_intent_handler("focus")


def test_route_message_falls_back_to_rag_for_unhandled_intent():
    with patch(
        "intent_router.rag_answer",
        new=AsyncMock(
            return_value={
                "answer": "from rag",
                "sources": [],
                "actions": [],
            }
        ),
    ) as rag:
        result = asyncio.run(intent_router.route_message("backlog"))

    assert result["routed_to"] == "rag"
    assert result["answer"] == "from rag"
    rag.assert_awaited_once()


def test_portfolio_handler():
    portfolio = SimpleNamespace(
        total_value="100.00",
        holdings=[
            SimpleNamespace(
                name="Example",
                ticker="EX",
                total_value="100.00",
            )
        ],
    )

    with patch(
        "portfolio.get_portfolio",
        new=AsyncMock(return_value=portfolio),
    ):
        result = asyncio.run(intent_router.route_message("how's my portfolio doing"))

    assert result["routed_to"] == "portfolio"
    assert "100.00" in result["answer"]


def test_service_status_handler_all_services():
    with patch(
        "service_health.check_all_services",
        new=AsyncMock(
            return_value=[
                SimpleNamespace(
                    name="pythia",
                    status="up",
                    version="abc1234",
                    error=None,
                ),
                SimpleNamespace(
                    name="clio",
                    status="down",
                    version="",
                    error="Connection timed out",
                ),
            ]
        ),
    ):
        result = asyncio.run(intent_router.route_message("what services are running"))

    assert result["routed_to"] == "service_status"
    assert "1 of 2 services are up." in result["answer"]
    assert "pythia" in result["answer"]
    assert "clio" in result["answer"]


def test_service_status_handler_specific_service():
    with patch(
        "service_health.check_all_services",
        new=AsyncMock(
            return_value=[
                SimpleNamespace(
                    name="pythia",
                    status="up",
                    version="abc1234",
                    error=None,
                ),
                SimpleNamespace(
                    name="clio",
                    status="down",
                    version="",
                    error=None,
                ),
            ]
        ),
    ):
        result = asyncio.run(intent_router.route_message("is pythia up?"))

    assert result["routed_to"] == "service_status"
    assert "pythia is up." in result["answer"]
    assert "clio" not in result["answer"]


def test_service_status_handler_fails_soft():
    with patch(
        "service_health.check_all_services",
        new=AsyncMock(side_effect=Exception("boom")),
    ):
        result = asyncio.run(intent_router.route_message("service status"))

    assert result["answer"] == "I couldn't fetch service status right now."
