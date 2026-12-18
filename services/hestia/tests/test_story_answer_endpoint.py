import asyncio
import inspect
from unittest.mock import AsyncMock, patch

import pytest
from models import AnswerRequest
from src import main

ANSWER_URL = "/internal/stories/COM-12/questions/q1/answer"


@pytest.fixture(autouse=True)
def _set_internal_api_key(monkeypatch, headers):
    from config import settings

    monkeypatch.setattr(settings, "api_key", headers["X-API-Key"])


def test_answer_route_registered_at_exact_path_post_only(app):
    routes = {route.path: route for route in app.routes}
    route = routes["/internal/stories/{id}/questions/{qid}/answer"]
    assert route.methods == {"POST"}
    assert route.tags == ["internal"]
    assert inspect.iscoroutinefunction(route.endpoint)
    parameters = inspect.signature(route.endpoint).parameters
    assert list(parameters) == ["id", "qid", "body"]
    assert parameters["body"].annotation is AnswerRequest
    assert "/internal/stories/{identifier}/questions/{qid}/answer" not in routes


@pytest.mark.parametrize(
    "payload", [{}, {"text": "   "}, {"option_id": "Yes", "text": "Both"}]
)
def test_answer_endpoint_returns_422_unless_exactly_one_answer(
    client, headers, payload
):
    with patch.object(main, "get_item", new_callable=AsyncMock) as get_item:
        response = client.post(ANSWER_URL, json=payload, headers=headers)

    assert response.status_code == 422
    get_item.assert_not_awaited()


@pytest.mark.parametrize("payload", [{"option_id": "Yes"}, {"text": "Do it"}])
def test_answer_endpoint_loads_story_via_get_item_and_returns_updated_state(
    client, headers, payload
):
    specs = {
        "app": "po",
        "id": "specs:COM-12",
        "acceptance_criteria": "Keep me",
        "blocked_questions": [
            {
                "id": "q1",
                "text": "Which?",
                "options": [{"label": "Yes"}],
                "allow_other": True,
                "asked_at": "2026-12-18T09:00:00+00:00",
                "asked_by": "oracle",
            }
        ],
    }
    with (
        patch.object(
            main, "get_item", new_callable=AsyncMock, return_value=specs
        ) as get,
        patch.object(
            main.clio_client, "put_item", new_callable=AsyncMock, return_value={}
        ) as put,
        patch.object(main, "add_comment", new_callable=AsyncMock, return_value={}),
        patch.object(
            main, "update_state", new_callable=AsyncMock, return_value={}
        ) as update_state,
    ):
        response = client.post(ANSWER_URL, json=payload, headers=headers)

    assert response.status_code == 200
    get.assert_awaited_once_with("po", "specs:COM-12")
    body = response.json()
    assert body["remaining"] == 0
    assert body["state_changed"] is True
    assert body["identifier"] == "COM-12"
    put.assert_awaited_once()
    update_state.assert_awaited_once_with("COM-12", "Todo")


def test_answer_endpoint_returns_404_when_story_missing(client, headers):
    with (
        patch.object(
            main, "get_item", new_callable=AsyncMock, return_value=None
        ) as get,
        patch.object(main.clio_client, "put_item", new_callable=AsyncMock) as put,
        patch.object(main, "add_comment", new_callable=AsyncMock) as add_comment,
        patch.object(main, "update_state", new_callable=AsyncMock) as update_state,
    ):
        response = client.post(ANSWER_URL, json={"option_id": "Yes"}, headers=headers)

    assert response.status_code == 404
    assert response.json() == {"detail": "story not found"}
    get.assert_awaited_once_with("po", "specs:COM-12")
    put.assert_not_awaited()
    add_comment.assert_not_awaited()
    update_state.assert_not_awaited()


def test_get_item_wrapper_delegates_to_clio_client():
    with patch.object(
        main.clio_client, "get_item", new_callable=AsyncMock, return_value={"ok": True}
    ) as get:
        assert asyncio.run(main.get_item("po", "specs:COM-1")) == {"ok": True}

    get.assert_awaited_once_with("po", "specs:COM-1")
