from copy import deepcopy
from unittest.mock import AsyncMock

import httpx
import pytest

import sophia_routes
import story_templates as store
from athena_client import UpstreamError

BASE = "/api/v1/story-templates"
TEMPLATE = {"id": "team", "name": "Team template", "content": "original"}


@pytest.fixture(autouse=True)
def clio_kv(monkeypatch):
    items = {}

    async def get(app, item_id):
        return deepcopy(items.get((app, item_id)))

    async def put(app, item_id, **fields):
        item = {"app": app, "id": item_id, **fields}
        items[app, item_id] = deepcopy(item)
        return item

    async def query(app, id_prefix=None, *, strict=False):
        return deepcopy(
            [
                item
                for (namespace, item_id), item in items.items()
                if namespace == app
                and (id_prefix is None or item_id.startswith(id_prefix))
            ]
        )

    monkeypatch.setattr(store, "get_item", get)
    monkeypatch.setattr(store, "put_item", put)
    monkeypatch.setattr(store, "query_items", query)


def test_template_lifecycle(client, headers):
    response = client.get(BASE, headers=headers)
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["version_id"] == "default@v1"

    response = client.post(BASE, json=TEMPLATE, headers=headers)
    assert response.status_code == 200
    first = response.json()
    assert first["version_id"] == "team@v1"
    assert client.get(f"{BASE}/team", headers=headers).json() == first
    assert client.get(BASE, headers=headers).json()["total"] == 2

    response = client.put(
        f"{BASE}/team",
        json={"content": "updated", "expected_version": 1},
        headers=headers,
    )
    assert response.status_code == 200
    second = response.json()
    assert second["version_id"] == "team@v2"
    assert second["content"] == "updated"
    assert second["history"][0]["content"] == "original"

    response = client.get(f"{BASE}/team/versions", headers=headers)
    assert response.status_code == 200
    versions = response.json()
    assert versions["current_version_id"] == "team@v2"
    assert [item["is_current"] for item in versions["items"]] == [True, False]
    for snapshot in versions["items"]:
        response = client.get(
            f"{BASE}/team/versions/{snapshot['version']}", headers=headers
        )
        assert response.status_code == 200
        assert response.json() == snapshot
    assert client.get(f"{BASE}/team/versions/99", headers=headers).status_code == 404


def test_usage_and_analytics_endpoints(client, headers):
    assert client.post(BASE, json=TEMPLATE, headers=headers).status_code == 200
    response = client.post(f"{BASE}/team/usage", headers=headers)
    assert response.status_code == 200 and response.json()["uses"] == 1
    response = client.post(
        f"{BASE}/team/usage", json={"source": "manual", "count": 2}, headers=headers
    )
    assert response.status_code == 200 and response.json()["uses"] == 3
    response = client.post(
        f"{BASE}/team/edits",
        json={"fields": ["Test Plan", "test-plan", "Title"], "source": "manual"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["field_edit_counts"] == {"test_plan": 1, "title": 1}
    assert response.json()["total_field_edits"] == 2

    response = client.get(f"{BASE}/team/analytics", headers=headers)
    assert response.status_code == 200
    team = response.json()
    assert team["version_id"] == "team@v1"
    assert team["uses"] == 3 and team["total_field_edits"] == 2
    assert team["most_edited_fields"] == [
        {"field": "test_plan", "count": 1},
        {"field": "title", "count": 1},
    ]
    response = client.get(f"{BASE}/analytics", headers=headers)
    assert response.status_code == 200
    aggregate = response.json()
    assert aggregate["total"] == 2
    assert aggregate["totals"] == {"templates": 2, "uses": 3, "total_field_edits": 2}
    default, actual_team = aggregate["items"]
    assert default["id"] == "default" and default["uses"] == 0
    assert actual_team == team


@pytest.mark.parametrize(
    ("method", "path", "body", "status"),
    [
        ("GET", "/missing", None, 404),
        ("GET", "/missing/analytics", None, 404),
        ("GET", "/missing/versions", None, 404),
        ("GET", "/missing/versions/1", None, 404),
        ("PUT", "/missing", {"name": "New name"}, 404),
        ("POST", "/missing/usage", None, 404),
        ("POST", "/missing/edits", {"fields": ["title"]}, 404),
        ("POST", "", {**TEMPLATE, "id": "default"}, 409),
        ("POST", "", {**TEMPLATE, "id": "Invalid ID"}, 400),
        ("PUT", "/default", {}, 400),
        ("POST", "/default/usage", {"count": 0}, 400),
        ("POST", "/default/edits", {"fields": []}, 400),
    ],
)
def test_template_error_mapping(client, headers, method, path, body, status):
    response = client.request(method, f"{BASE}{path}", json=body, headers=headers)
    assert response.status_code == status


def test_conflict_details(client, headers):
    response = client.put(
        f"{BASE}/default",
        json={"content": "stale", "expected_version": 2},
        headers=headers,
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert (detail["expected"], detail["actual"]) == (2, 1)


def test_clio_failures_are_bad_gateway(client, headers, monkeypatch):
    monkeypatch.setattr(
        store, "put_item", AsyncMock(side_effect=httpx.ConnectError("offline"))
    )
    response = client.post(BASE, json=TEMPLATE, headers=headers)
    assert response.status_code == 502
    assert "offline" in response.json()["detail"]

    monkeypatch.setattr(
        store, "get_item", AsyncMock(side_effect=UpstreamError("offline"))
    )
    assert client.get(f"{BASE}/default", headers=headers).status_code == 502


def test_routes_require_admin_when_cognito_configured(
    client, _cognito_configured, non_admin_headers
):
    assert client.get(BASE).status_code == 401
    assert client.post(BASE, json=TEMPLATE).status_code == 401
    assert client.get(f"{BASE}/analytics", headers=non_admin_headers).status_code == 403


def test_sophia_passes_template_selection_and_returns_version(
    client, headers, monkeypatch
):
    metadata = {
        "template_id": "team",
        "template_version": 2,
        "template_version_id": "team@v2",
    }
    suggest = AsyncMock(return_value={"title": "Suggested", **metadata})
    create = AsyncMock(
        return_value={"title": "Created", "identifier": "COM-900", **metadata}
    )
    monkeypatch.setattr(sophia_routes, "suggest_story", suggest)
    monkeypatch.setattr(sophia_routes, "create_story_from_input", create)
    suggested = client.post(
        "/po/suggest-story", params={"template_id": "team"}, headers=headers
    )
    created = client.post(
        "/po/create-from-input",
        json={"input": "Build this", "profile": "admin", "template_id": "team"},
        headers=headers,
    )
    suggest.assert_awaited_once_with(user_id="default", template_id="team")
    create.assert_awaited_once_with("Build this", "admin", "team")
    for response in (suggested, created):
        assert response.status_code == 200
        assert {key: response.json()[key] for key in metadata} == metadata
