import asyncio
import logging
from unittest.mock import ANY, AsyncMock, MagicMock, call

import httpx
import pytest
from fastapi.testclient import TestClient

import main
import openapi_aggregation as oa


ATHENA_URL = "http://athena.test"
PYTHIA_URL = "http://pythia.test"
ATHENA_OPENAPI = f"{ATHENA_URL}/openapi.json"
PYTHIA_OPENAPI = f"{PYTHIA_URL}/openapi.json"
UPSTREAMS = [("athena", ATHENA_URL), ("pythia", PYTHIA_URL)]


@pytest.fixture(autouse=True)
def reset_openapi_cache():
    main.app.openapi_schema = None
    yield
    main.app.openapi_schema = None


@pytest.fixture
def _async_client(monkeypatch):
    def install(responses: dict[str, object]):
        def get(url, headers=None):
            value = responses[url]
            if isinstance(value, Exception):
                raise value
            if isinstance(value, MagicMock):
                return value
            return MagicMock(raise_for_status=lambda: None, json=lambda: value)

        client = MagicMock()
        client.get = AsyncMock(side_effect=get)
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client_cls = MagicMock(return_value=client)
        monkeypatch.setattr(oa, "_make_client", lambda: client_cls())
        return client

    return install


def _base_schema():
    return {
        "openapi": "3.1.0",
        "paths": {"/health": {"get": {}}},
        "components": {"schemas": {}},
    }


def _upstream_schema(path, component):
    ref = {"$ref": f"#/components/schemas/{component}"}
    return {
        "openapi": "3.1.0",
        "paths": {
            path: {
                "get": {
                    "responses": {
                        "200": {"content": {"application/json": {"schema": ref}}}
                    }
                }
            }
        },
        "components": {"schemas": {component: {"type": "object"}}},
    }


def _path_ref(schema, path):
    response = schema["paths"][path]["get"]["responses"]["200"]
    return response["content"]["application/json"]["schema"]["$ref"]


def test_successful_merge_of_two_upstream_schemas(_async_client):
    client = _async_client(
        {
            ATHENA_OPENAPI: _upstream_schema("/items", "Item"),
            PYTHIA_OPENAPI: _upstream_schema("/ask", "Question"),
        }
    )
    base = _base_schema()

    schema = asyncio.run(oa.build_aggregated_openapi(base, upstreams=UPSTREAMS))

    assert _path_ref(schema, "/athena/items") == "#/components/schemas/athena__Item"
    assert _path_ref(schema, "/pythia/ask") == "#/components/schemas/pythia__Question"
    assert set(schema["components"]["schemas"]) == {"athena__Item", "pythia__Question"}
    assert schema["x-upstreams"]["athena"]["status"] == "merged"
    assert schema["x-upstreams"]["pythia"]["status"] == "merged"
    assert schema["x-aggregated"] is True
    assert base == _base_schema()
    assert client.get.await_count == 2
    assert client.get.await_args_list == [
        call(ATHENA_OPENAPI, headers=ANY),
        call(PYTHIA_OPENAPI, headers=ANY),
    ]


def test_collision_prefixing_for_duplicate_paths_and_components(_async_client):
    upstream = _upstream_schema("/search", "Result")
    upstream["components"]["schemas"]["Result"]["properties"] = {
        "next": {"$ref": "#/components/schemas/Result"}
    }
    _async_client({ATHENA_OPENAPI: upstream, PYTHIA_OPENAPI: upstream})

    schema = asyncio.run(oa.build_aggregated_openapi(_base_schema(), upstreams=UPSTREAMS))

    components = schema["components"]["schemas"]
    for service in ("athena", "pythia"):
        component = f"{service}__Result"
        ref = f"#/components/schemas/{component}"
        assert _path_ref(schema, f"/{service}/search") == ref
        assert components[component]["properties"]["next"]["$ref"] == ref
    assert "Result" not in components
    assert "/search" not in schema["paths"]


def test_upstream_exception_is_skipped_and_merged_fail_soft(_async_client, caplog):
    _async_client(
        {
            ATHENA_OPENAPI: _upstream_schema("/items", "Item"),
            PYTHIA_OPENAPI: httpx.ConnectError("refused"),
        }
    )

    with caplog.at_level(logging.WARNING, logger="openapi_aggregation"):
        schema = asyncio.run(
            oa.build_aggregated_openapi(_base_schema(), upstreams=UPSTREAMS)
        )

    assert isinstance(schema, dict)
    assert schema["x-aggregated"] is True
    assert "/athena/items" in schema["paths"]
    assert not any(path.startswith("/pythia/") for path in schema["paths"])
    assert schema["x-upstreams"]["athena"]["status"] == "merged"
    assert schema["x-upstreams"]["pythia"]["status"] == "skipped"
    assert any(
        record.name == "openapi_aggregation"
        and record.levelno == logging.WARNING
        and "skipped pythia" in record.getMessage()
        for record in caplog.records
    )


def test_upstream_http_error_is_skipped(_async_client):
    request = httpx.Request("GET", PYTHIA_OPENAPI)
    response = MagicMock()
    response.raise_for_status.side_effect = httpx.HTTPStatusError(
        "upstream unavailable",
        request=request,
        response=httpx.Response(503, request=request),
    )
    _async_client(
        {
            ATHENA_OPENAPI: _upstream_schema("/items", "Item"),
            PYTHIA_OPENAPI: response,
        }
    )

    schema = asyncio.run(oa.build_aggregated_openapi(_base_schema(), upstreams=UPSTREAMS))

    assert schema["x-upstreams"]["athena"]["status"] == "merged"
    assert schema["x-upstreams"]["pythia"]["status"] == "skipped"
    response.raise_for_status.assert_called_once_with()
    response.json.assert_not_called()


def test_invalid_upstream_schema_is_skipped(_async_client):
    _async_client({PYTHIA_OPENAPI: {"paths": [], "components": {}}})

    schema = asyncio.run(
        oa.build_aggregated_openapi(_base_schema(), upstreams=[UPSTREAMS[1]])
    )

    assert schema["x-upstreams"]["pythia"]["status"] == "skipped"
    assert schema["paths"] == _base_schema()["paths"]


def test_cache_reset_between_cases(monkeypatch):
    assert main.app.openapi_schema is None
    main.app.openapi_schema = {"stale": True}
    monkeypatch.setattr(oa, "default_upstreams", lambda: [])
    client = TestClient(main.app)

    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.json() == main.app.openapi_schema
    assert main.app.openapi_schema["x-aggregated"] is True
    assert "stale" not in main.app.openapi_schema


def test_cache_reset_followup():
    assert main.app.openapi_schema is None
