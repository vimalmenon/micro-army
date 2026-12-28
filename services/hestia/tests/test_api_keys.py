"""Tests for the Infisical API keys listing endpoint and helpers."""

from unittest.mock import patch

import secrets_browser
import secrets_routes
from auth.dependencies import require_admin
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

API_KEYS_PATH = "/api/v1/api-keys"


def _dependency_calls(dependant: Dependant):
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _dependency_calls(dependency)


# --- is_api_key ---


def test_is_api_key_matches_common_patterns():
    assert secrets_browser.is_api_key("DEEPSEEK_API_KEY")
    assert secrets_browser.is_api_key("alibaba_api_key")
    assert secrets_browser.is_api_key("SOME_APIKEY")
    assert secrets_browser.is_api_key("MY-API-KEY")
    assert secrets_browser.is_api_key("myapikey")


def test_is_api_key_rejects_non_keys():
    assert not secrets_browser.is_api_key("DATABASE_URL")
    assert not secrets_browser.is_api_key("LINEAR_TOKEN")
    assert not secrets_browser.is_api_key("SECRET_VALUE")
    assert not secrets_browser.is_api_key("")


# --- _infer_provider ---


def test_infer_provider_deepseek():
    assert secrets_browser._infer_provider("DEEPSEEK_API_KEY") == "deepseek"
    assert secrets_browser._infer_provider("deepseek_api_key_v2") == "deepseek"


def test_infer_provider_alibaba():
    assert secrets_browser._infer_provider("ALIBABA_API_KEY") == "alibaba"
    assert secrets_browser._infer_provider("DASHSCOPE_API_KEY") == "alibaba"
    assert secrets_browser._infer_provider("QWEN_API_KEY") == "alibaba"


def test_infer_provider_unknown():
    assert secrets_browser._infer_provider("SOME_API_KEY") is None
    assert secrets_browser._infer_provider("GENERIC_APIKEY") is None


# --- list_api_keys ---


def _api_key_secret(key, path="/hestia", value="secret-value"):
    return {
        "secretKey": key,
        "secretPath": path,
        "type": "shared",
        "version": 1,
        "updatedAt": "today",
        "secretComment": "",
        "secretValue": value,
    }


def test_list_api_keys_returns_only_api_keys():
    secrets = [
        _api_key_secret("DEEPSEEK_API_KEY"),
        _api_key_secret("DATABASE_URL"),
        _api_key_secret("ALIBABA_API_KEY"),
        _api_key_secret("SOME_TOKEN"),
    ]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=secrets),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[]),
    ):
        result = secrets_browser.list_api_keys()

    assert result["count"] == 2
    keys = [item["key"] for item in result["api_keys"]]
    assert "DEEPSEEK_API_KEY" in keys
    assert "ALIBABA_API_KEY" in keys
    assert "DATABASE_URL" not in keys
    assert "SOME_TOKEN" not in keys


def test_list_api_keys_masks_values():
    secrets = [_api_key_secret("DEEPSEEK_API_KEY", value="super-secret")]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=secrets),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[]),
    ):
        result = secrets_browser.list_api_keys()

    assert result["api_keys"][0]["masked_value"] == secrets_browser.MASK
    assert result["api_keys"][0]["value_length"] == len("super-secret")


def test_list_api_keys_filters_by_provider():
    secrets = [
        _api_key_secret("DEEPSEEK_API_KEY"),
        _api_key_secret("ALIBABA_API_KEY"),
        _api_key_secret("DASHSCOPE_API_KEY"),
    ]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=secrets),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[]),
    ):
        deepseek = secrets_browser.list_api_keys(provider="deepseek")
        alibaba = secrets_browser.list_api_keys(provider="alibaba")

    assert deepseek["count"] == 1
    assert deepseek["api_keys"][0]["key"] == "DEEPSEEK_API_KEY"
    assert deepseek["api_keys"][0]["provider"] == "deepseek"

    assert alibaba["count"] == 2
    alibaba_keys = [item["key"] for item in alibaba["api_keys"]]
    assert "ALIBABA_API_KEY" in alibaba_keys
    assert "DASHSCOPE_API_KEY" in alibaba_keys


def test_list_api_keys_returns_by_provider_totals():
    secrets = [
        _api_key_secret("DEEPSEEK_API_KEY"),
        _api_key_secret("ALIBABA_API_KEY"),
        _api_key_secret("UNKNOWN_API_KEY"),
    ]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=secrets),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[]),
    ):
        result = secrets_browser.list_api_keys()

    assert result["by_provider"] == {"alibaba": 1, "deepseek": 1, "unknown": 1}


def test_list_api_keys_includes_usage_metadata():
    secret = _api_key_secret("DEEPSEEK_API_KEY")
    crd = {
        "spec": {
            "managedSecretReference": {
                "secretNamespace": "microservices",
                "secretName": "hestia-secrets",
                "template": {
                    "data": {
                        "DEEPSEEK_API_KEY": '{{ (index . "DEEPSEEK_API_KEY").Value }}'
                    }
                },
            }
        }
    }

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=[secret]),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[crd]),
    ):
        result = secrets_browser.list_api_keys()

    assert result["api_keys"][0]["used_by"] == [
        {"namespace": "microservices", "secret": "hestia-secrets"}
    ]


def test_list_api_keys_empty_when_no_secrets():
    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=[]),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[]),
    ):
        result = secrets_browser.list_api_keys()

    assert result == {"api_keys": [], "count": 0, "by_provider": {}}


def test_list_api_keys_provider_filter_case_insensitive():
    secrets = [_api_key_secret("DEEPSEEK_API_KEY")]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=secrets),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[]),
    ):
        result = secrets_browser.list_api_keys(provider="DEEPSEEK")

    assert result["count"] == 1


# --- Route registration ---


def test_api_keys_route_registered_in_app(app):
    routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == API_KEYS_PATH
        and "GET" in route.methods
    ]
    assert len(routes) == 1


def test_api_keys_route_depends_on_require_admin(app):
    routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.path == API_KEYS_PATH
    ]
    for route in routes:
        assert require_admin in _dependency_calls(route.dependant), route.path


def test_api_keys_browser_requires_admin(client, admin_headers):
    payload = {"api_keys": [], "count": 0, "by_provider": {}}
    with patch("secrets_routes.list_api_keys", return_value=payload) as browse:
        assert client.get(API_KEYS_PATH).status_code == 401
        browse.assert_not_called()

        response = client.get(API_KEYS_PATH, headers=admin_headers)
        assert response.status_code == 200
        assert response.json() == payload
        browse.assert_called_once_with(None)


def test_api_keys_browser_passes_provider_filter(client, admin_headers):
    payload = {"api_keys": [], "count": 0, "by_provider": {}}
    with patch("secrets_routes.list_api_keys", return_value=payload) as browse:
        response = client.get(
            f"{API_KEYS_PATH}?provider=deepseek", headers=admin_headers
        )
        assert response.status_code == 200
        browse.assert_called_once_with("deepseek")
