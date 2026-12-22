from unittest.mock import AsyncMock, patch

import pytest
from agent_lessons import AgentLessonNotFoundError
from athena_client import UpstreamError

BASE = "/api/v1/agent-lessons/oracle"
LESSON = {
    "id": "lesson-1",
    "agent_id": "oracle",
    "text": "Check assumptions",
    "source_outcome_id": "outcome-1",
    "evidence": "",
    "provenance": {"source_outcome_id": "outcome-1", "evidence": ""},
    "created_at": "2026-01-01T00:00:00+00:00",
    "hit_count": 0,
    "status": "active",
    "retired_at": None,
}


def test_list_lessons(client, admin_headers):
    with patch("src.main.list_lessons", AsyncMock(return_value=[LESSON])) as fetch:
        response = client.get(
            "/api/v1/agent-lessons/%20oracle%20",
            headers=admin_headers,
            params={"status": "active"},
        )
    assert response.status_code == 200
    assert response.json() == {"agent_id": "oracle", "items": [LESSON]}
    fetch.assert_awaited_once_with(" oracle ", status="active")


def test_add_lesson_passes_provenance(client, admin_headers):
    body = {"text": LESSON["text"], "provenance": {"source_outcome_id": "outcome-1"}}
    with patch("src.main.add_lesson", AsyncMock(return_value=LESSON)) as add:
        response = client.post(BASE, headers=admin_headers, json=body)
    assert response.status_code == 200
    assert response.json() == LESSON
    add.assert_awaited_once_with(
        "oracle",
        body["text"],
        source_outcome_id="",
        evidence="",
        provenance=body["provenance"],
    )


@pytest.mark.parametrize(
    ("method", "suffix"), [("POST", "/lesson-1/retire"), ("DELETE", "/lesson-1")]
)
def test_retire_lesson(client, admin_headers, method, suffix):
    retired = {**LESSON, "status": "retired", "retired_at": "2026-01-02T00:00:00+00:00"}
    with patch("src.main.retire_lesson", AsyncMock(return_value=retired)) as retire:
        response = client.request(method, BASE + suffix, headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == retired
    retire.assert_awaited_once_with("oracle", "lesson-1")


@pytest.mark.parametrize(
    ("method", "suffix", "kwargs", "detail"),
    [
        ("GET", "", {"params": {"status": "invalid"}}, "invalid lesson status"),
        (
            "POST",
            "",
            {"json": {"text": "Check assumptions"}},
            "provenance is required (source_outcome_id or evidence)",
        ),
        ("POST", "/%20/retire", {}, "lesson_id is required"),
    ],
)
def test_validation_errors(client, admin_headers, method, suffix, kwargs, detail):
    response = client.request(method, BASE + suffix, headers=admin_headers, **kwargs)
    assert response.status_code == 400
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    ("method", "suffix", "handler", "body"),
    [
        ("GET", "", "list_lessons", None),
        ("POST", "", "add_lesson", {"text": "Check assumptions", "evidence": "report"}),
        ("POST", "/lesson-1/retire", "retire_lesson", None),
    ],
)
def test_lesson_routes_map_upstream_error(
    client, admin_headers, method, suffix, handler, body
):
    with patch(
        f"src.main.{handler}", AsyncMock(side_effect=UpstreamError("Clio offline"))
    ):
        response = client.request(
            method, BASE + suffix, headers=admin_headers, json=body
        )
    assert response.status_code == 502
    assert response.json() == {"detail": "Clio offline"}


def test_retire_not_found(client, admin_headers):
    with patch(
        "src.main.retire_lesson",
        AsyncMock(side_effect=AgentLessonNotFoundError("lesson missing not found")),
    ):
        response = client.post(f"{BASE}/missing/retire", headers=admin_headers)
    assert response.status_code == 404
    assert response.json() == {"detail": "lesson missing not found"}


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("GET", "", None),
        ("POST", "", {"text": "Check assumptions", "evidence": "report"}),
        ("POST", "/lesson-1/retire", None),
        ("DELETE", "/lesson-1", None),
    ],
)
def test_lesson_routes_require_admin(client, non_admin_headers, method, suffix, body):
    response = client.request(
        method, BASE + suffix, headers=non_admin_headers, json=body
    )
    assert response.status_code == 403
