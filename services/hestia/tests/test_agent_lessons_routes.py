from copy import deepcopy
from unittest.mock import AsyncMock, patch

import agent_lessons as store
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
    "scope": "role",
    "scope_id": "oracle",
    "profile_id": "",
    "evidence_count": 1,
    "version": 1,
    "updated_at": "2026-01-01T00:00:00+00:00",
    "approvals": [],
    "history": [
        {
            "action": "created",
            "at": "2026-01-01T00:00:00+00:00",
            "version": 1,
            "scope": "role",
            "scope_id": "oracle",
        }
    ],
}


@pytest.fixture
def lesson_documents(monkeypatch):
    docs = {"oracle": {"lessons": [LESSON]}}

    async def fetch(app, key):
        return deepcopy(docs.get(key))

    async def save(app, key, **data):
        docs[key] = deepcopy(data)

    monkeypatch.setattr(store, "get_item", fetch)
    monkeypatch.setattr(store, "put_item", save)
    return docs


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


def test_list_lessons_passes_scope(client, admin_headers):
    params = {
        "scope": "profile",
        "scope_id": "completeautomate",
        "profile_id": "completeautomate",
    }
    with patch("src.main.list_lessons", AsyncMock(return_value=[])) as fetch:
        response = client.get(BASE, headers=admin_headers, params=params)
    assert response.status_code == 200
    fetch.assert_awaited_once_with("oracle", status=None, **params)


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


def test_add_lesson_passes_scope(client, admin_headers):
    scope = {"scope": "profile", "profile_id": "completeautomate", "evidence_count": 0}
    with patch("src.main.add_lesson", AsyncMock(return_value=LESSON)) as add:
        response = client.post(
            BASE, headers=admin_headers, json={"text": LESSON["text"], **scope}
        )
    assert response.status_code == 200
    add.assert_awaited_once_with(
        "oracle",
        LESSON["text"],
        source_outcome_id="",
        evidence="",
        provenance=None,
        **scope,
    )


@pytest.mark.parametrize(
    ("method", "suffix"), [("POST", "/lesson-1/retire"), ("DELETE", "/lesson-1")]
)
@pytest.mark.parametrize("profile", [{}, {"profile_id": "completeautomate"}])
def test_retire_lesson(client, admin_headers, method, suffix, profile):
    retired = {**LESSON, "status": "retired", "retired_at": "2026-01-02T00:00:00+00:00"}
    with patch("src.main.retire_lesson", AsyncMock(return_value=retired)) as retire:
        response = client.request(
            method, BASE + suffix, headers=admin_headers, params=profile
        )
    assert response.status_code == 200
    assert response.json() == retired
    retire.assert_awaited_once_with("oracle", "lesson-1", **profile)


def test_precedence_response(client, admin_headers, lesson_documents):
    response = client.get(
        f"{BASE}/precedence",
        headers=admin_headers,
        params={"profile_id": "completeautomate"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "agent_id": "oracle",
        "profile_id": "completeautomate",
        "precedence": ["profile", "role", "shared"],
        "groups": [
            {
                "scope": "profile",
                "scope_id": "completeautomate",
                "rank": 0,
                "items": [],
            },
            {"scope": "role", "scope_id": "oracle", "rank": 1, "items": [LESSON]},
            {"scope": "shared", "scope_id": "", "rank": 2, "items": []},
        ],
        "items": [LESSON],
    }


def test_promote_and_demote_response(client, admin_headers, lesson_documents):
    response = client.post(
        f"{BASE}/lesson-1/promote",
        headers=admin_headers,
        json={"approval": {"approved_by": "Vimal", "note": "Approved"}},
    )
    assert response.status_code == 200
    promoted = response.json()
    assert promoted["version"] == 2 and promoted["scope"] == "shared"
    assert promoted["approvals"][0]["approved_by"] == "Vimal"
    assert lesson_documents["shared"]["lessons"] == [promoted]

    response = client.post(
        f"{BASE}/lesson-1/demote",
        headers=admin_headers,
        json={
            "scope": "profile",
            "profile_id": "completeautomate",
            "reason": "Profile only",
        },
    )
    assert response.status_code == 200
    demoted = response.json()
    assert demoted["version"] == 3 and demoted["scope_id"] == "completeautomate"
    assert demoted["history"][:-1] == promoted["history"]
    assert demoted["history"][-1]["reason"] == "Profile only"
    assert lesson_documents["profile:completeautomate"]["lessons"] == [demoted]


@pytest.mark.parametrize(
    ("path", "body", "status", "detail"),
    [
        (
            "/lesson-1/promote",
            {},
            400,
            "promotion to shared requires an explicit approval record",
        ),
        (
            "/lesson-1/promote",
            {"approved_by": "Elara"},
            400,
            "promotion to shared requires approval by Vimal or a delegate named by Vimal",
        ),
        (
            "/lesson-1/promote",
            {"approval": {"note": "No approver"}},
            400,
            "promotion to shared requires an explicit approval record",
        ),
        (
            "/lesson-1/promote",
            {"scope": "role"},
            400,
            "promotion target must be shared",
        ),
        ("/missing/promote", {"approved_by": "Vimal"}, 404, "lesson missing not found"),
        (
            "/lesson-1/demote",
            {"scope": "profile", "profile_id": "completeautomate"},
            400,
            "demotion must lower scope precedence",
        ),
        (
            "/lesson-1/demote",
            {"scope": "shared"},
            400,
            "demotion target must be role or profile",
        ),
        ("/missing/demote", {"scope": "role"}, 404, "lesson missing not found"),
    ],
)
def test_movement_errors(
    client, admin_headers, lesson_documents, path, body, status, detail
):
    response = client.post(BASE + path, headers=admin_headers, json=body)
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert lesson_documents == {"oracle": {"lessons": [LESSON]}}


def test_precedence_validation_error(client, admin_headers):
    response = client.get("/api/v1/agent-lessons/%20/precedence", headers=admin_headers)
    assert response.status_code == 400
    assert response.json() == {"detail": "agent_id is required"}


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
        (
            "POST",
            "",
            {
                "json": {
                    "text": "Check assumptions",
                    "evidence": "report",
                    "evidence_count": True,
                }
            },
            "evidence_count must be a non-negative integer",
        ),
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
        ("GET", "/precedence", "lessons_precedence", None),
        ("POST", "/lesson-1/promote", "promote_lesson", {"approved_by": "Vimal"}),
        ("POST", "/lesson-1/demote", "demote_lesson", {"scope": "role"}),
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
        ("GET", "/precedence", None),
        ("POST", "/lesson-1/promote", {"approved_by": "Vimal"}),
        ("POST", "/lesson-1/demote", {"scope": "role"}),
    ],
)
def test_lesson_routes_require_admin(client, non_admin_headers, method, suffix, body):
    response = client.request(
        method, BASE + suffix, headers=non_admin_headers, json=body
    )
    assert response.status_code == 403
