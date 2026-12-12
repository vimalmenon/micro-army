"""Tests for workflow step routes."""

from unittest.mock import AsyncMock, patch

from src.main import app


def test_workflow_step_routes_registered():
    paths = {r.path for r in app.routes}
    assert "/workflow-steps" in paths
    assert "/workflow-steps/{step_id}" in paths


def test_list_steps_route(client):
    item = {
        "id": "1",
        "name": "Research",
        "purpose": "",
        "outputs": [],
        "research_only": False,
        "order": 0,
        "created_at": "",
        "updated_at": "",
    }
    with patch("sophia_routes.list_steps", new=AsyncMock(return_value=[item])):
        response = client.get("/workflow-steps")

    assert response.status_code == 200
    assert response.json()["items"][0]["name"] == "Research"


def test_get_step_not_found(client):
    with patch("sophia_routes.get_step", new=AsyncMock(return_value=None)):
        response = client.get("/workflow-steps/nope")

    assert response.status_code == 404


def test_create_step_route(client):
    item = {
        "id": "1",
        "name": "Research",
        "purpose": "",
        "outputs": [],
        "research_only": False,
        "order": 0,
        "created_at": "",
        "updated_at": "",
    }
    with patch("sophia_routes.create_step", new=AsyncMock(return_value=item)):
        response = client.post(
            "/workflow-steps",
            json={"name": "Research", "purpose": "Find sources"},
        )

    assert response.status_code == 200
    assert response.json()["name"] == "Research"


def test_delete_step_route(client):
    with patch("sophia_routes.delete_step", new=AsyncMock(return_value=True)):
        response = client.delete("/workflow-steps/abc")

    assert response.status_code == 204
