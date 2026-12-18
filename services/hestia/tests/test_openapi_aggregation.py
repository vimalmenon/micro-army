import httpx
import main
import openapi_aggregation as oa
import pytest
from fastapi.testclient import TestClient


class _FakeAsyncClient:
    """Minimal stand-in for httpx.AsyncClient used by openapi_aggregation."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, headers=None):
        self.calls.append(url)
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, dict):
            return httpx.Response(200, json=result, request=httpx.Request("GET", url))
        return httpx.Response(result, request=httpx.Request("GET", url))


@pytest.fixture(autouse=True)
def _reset_openapi_schema():
    main.reset_aggregated_openapi_cache()
    yield
    main.reset_aggregated_openapi_cache()


def _athena_schema():
    return {
        "openapi": "3.1.0",
        "paths": {
            "/api/v1/wiki/items": {
                "get": {
                    "summary": "List wiki items",
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/WikiItem"}
                                }
                            }
                        }
                    },
                }
            }
        },
        "components": {"schemas": {"WikiItem": {"type": "object", "properties": {}}}},
    }


def test_get_openapi_json_returns_aggregated_schema_as_json(monkeypatch):
    fake = _FakeAsyncClient({"http://athena.test/openapi.json": _athena_schema()})
    monkeypatch.setattr(
        oa, "default_upstreams", lambda: [("athena", "http://athena.test")]
    )
    monkeypatch.setattr(oa, "_make_client", lambda: fake)
    client = TestClient(main.app)

    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    schema = response.json()
    assert schema["openapi"].startswith("3.")
    assert schema["x-aggregated"] is True
    assert "/health" in schema["paths"]
    assert "/api/v1/hub/knowledge/publish" in schema["paths"]
    assert "CognitoOAuth2" in schema["components"]["securitySchemes"]
    operation = schema["paths"]["/athena/api/v1/wiki/items"]["get"]
    merged_response = operation["responses"]["200"]
    ref = merged_response["content"]["application/json"]["schema"]["$ref"]
    assert ref == "#/components/schemas/athena__WikiItem"
    assert "athena__WikiItem" in schema["components"]["schemas"]
    assert schema["x-upstreams"]["athena"]["status"] == "merged"
    assert "/metrics" not in schema["paths"]


def test_app_openapi_schema_caches_merged_schema_after_first_request(monkeypatch):
    fake = _FakeAsyncClient({"http://athena.test/openapi.json": _athena_schema()})
    monkeypatch.setattr(
        oa, "default_upstreams", lambda: [("athena", "http://athena.test")]
    )
    monkeypatch.setattr(oa, "_make_client", lambda: fake)

    original_builder = main.build_aggregated_openapi
    calls = []

    async def _spy(base_schema):
        calls.append(base_schema)
        return await original_builder(base_schema)

    monkeypatch.setattr(main, "build_aggregated_openapi", _spy)
    client = TestClient(main.app)

    local = main.app.openapi()
    first = client.get("/openapi.json")
    cached = main.app.openapi_schema
    second = client.get("/openapi.json")

    assert first.status_code == second.status_code == 200
    assert "x-aggregated" not in local
    assert cached is not None
    assert cached["x-aggregated"] is True
    assert cached["x-upstreams"]["athena"]["status"] == "merged"
    assert len(calls) == 1
    assert len(fake.calls) == 1
    assert second.json() == first.json()
    assert main.app.openapi() is cached


def test_reset_aggregated_openapi_cache_is_importable_and_clears_both_caches(
    monkeypatch,
):
    from main import reset_aggregated_openapi_cache

    assert reset_aggregated_openapi_cache is main.reset_aggregated_openapi_cache
    assert callable(reset_aggregated_openapi_cache)
    fake = _FakeAsyncClient({"http://athena.test/openapi.json": _athena_schema()})
    monkeypatch.setattr(
        oa, "default_upstreams", lambda: [("athena", "http://athena.test")]
    )
    monkeypatch.setattr(oa, "_make_client", lambda: fake)
    client = TestClient(main.app)

    first = client.get("/openapi.json")

    assert first.status_code == 200
    assert first.json()["x-aggregated"] is True
    assert main._AGGREGATED_OPENAPI_CACHE is not None
    assert main.app.openapi_schema is main._AGGREGATED_OPENAPI_CACHE

    main.app.openapi_schema = None
    assert client.get("/openapi.json").json() == first.json()
    assert main.app.openapi_schema is main._AGGREGATED_OPENAPI_CACHE
    assert len(fake.calls) == 1

    reset_aggregated_openapi_cache()

    assert main.app.openapi_schema is None
    assert main._AGGREGATED_OPENAPI_CACHE is None

    second = client.get("/openapi.json")

    assert second.status_code == 200
    assert second.json()["x-aggregated"] is True
    assert len(fake.calls) == 2
    assert main._AGGREGATED_OPENAPI_CACHE is not None
    assert main.app.openapi_schema is main._AGGREGATED_OPENAPI_CACHE


def test_refresh_rebuilds_schema_with_changed_upstream_payload(monkeypatch):
    upstream_url = "http://athena.test/openapi.json"
    fake = _FakeAsyncClient({upstream_url: _athena_schema()})
    monkeypatch.setattr(
        oa, "default_upstreams", lambda: [("athena", "http://athena.test")]
    )
    monkeypatch.setattr(oa, "_make_client", lambda: fake)
    client = TestClient(main.app)

    first = client.get("/openapi.json")
    assert "/athena/api/v1/wiki/items" in first.json()["paths"]

    fake.responses[upstream_url] = {
        "openapi": "3.1.0",
        "paths": {
            "/api/v1/wiki/changed": {
                "get": {"responses": {"200": {"description": "ok"}}}
            }
        },
        "components": {"schemas": {}},
    }
    main.reset_aggregated_openapi_cache()

    second = client.get("/openapi.json")
    body = second.json()
    assert "/athena/api/v1/wiki/changed" in body["paths"]
    assert "/athena/api/v1/wiki/items" not in body["paths"]
    assert len(fake.calls) == 2
    assert body["x-upstreams"]["athena"]["status"] == "merged"


def test_metrics_route_remains_excluded_from_schema(monkeypatch):
    monkeypatch.setattr(oa, "default_upstreams", lambda: [])
    client = TestClient(main.app)

    schema = client.get("/openapi.json").json()

    assert "/metrics" not in schema["paths"]
    metrics_routes = [
        route for route in main.app.routes if getattr(route, "path", None) == "/metrics"
    ]
    assert len(metrics_routes) == 1
    assert metrics_routes[0].include_in_schema is False
    metrics_response = client.get("/metrics")
    assert metrics_response.status_code == 200


def test_aggregation_is_fail_soft_when_upstream_unreachable_or_invalid(monkeypatch):
    fake = _FakeAsyncClient(
        {
            "http://athena.test/openapi.json": httpx.ConnectError("refused"),
            "http://clio.test/openapi.json": {"not": "a schema"},
            "http://pythia.test/openapi.json": {"paths": {}, "components": "invalid"},
        }
    )
    monkeypatch.setattr(
        oa,
        "default_upstreams",
        lambda: [
            ("athena", "http://athena.test"),
            ("clio", "http://clio.test"),
            ("pythia", "http://pythia.test"),
        ],
    )
    monkeypatch.setattr(oa, "_make_client", lambda: fake)
    client = TestClient(main.app)

    response = client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert schema["x-aggregated"] is True
    assert "/health" in schema["paths"]
    assert not any(
        path.startswith(("/athena", "/clio", "/pythia")) for path in schema["paths"]
    )
    assert schema["x-upstreams"]["athena"]["status"] == "skipped"
    assert schema["x-upstreams"]["clio"]["status"] == "skipped"
    assert schema["x-upstreams"]["pythia"]["status"] == "skipped"
