import urllib.error
from unittest.mock import MagicMock, patch

import infisical_client


def test_post_json_success():
    response = MagicMock(read=lambda: b'{"accessToken":"at"}')
    with patch("infisical_client.urllib.request.urlopen", return_value=response):
        assert infisical_client._post_json("http://x", {"a": 1}) == {
            "accessToken": "at"
        }


def test_post_json_http_error_returns_none():
    error = urllib.error.HTTPError("http://x", 500, "boom", {}, None)
    with patch("infisical_client.urllib.request.urlopen", side_effect=error):
        assert infisical_client._post_json("http://x", {"a": 1}) is None


def test_post_json_url_error_returns_none():
    with patch(
        "infisical_client.urllib.request.urlopen",
        side_effect=urllib.error.URLError("timeout"),
    ):
        assert infisical_client._post_json("http://x", {"a": 1}) is None


def test_post_json_generic_exception_returns_none():
    with patch(
        "infisical_client.urllib.request.urlopen",
        side_effect=RuntimeError("x"),
    ):
        assert infisical_client._post_json("http://x", {"a": 1}) is None


def test_get_json_success_with_token():
    response = MagicMock(read=lambda: b'{"folders":[{"name":"hestia"}]}')
    with patch(
        "infisical_client.urllib.request.urlopen", return_value=response
    ) as urlopen:
        assert infisical_client._get_json("http://x", token="at") == {
            "folders": [{"name": "hestia"}]
        }

    request = urlopen.call_args[0][0]
    assert request.headers["Authorization"] == "Bearer at"


def test_get_json_http_error_returns_none():
    error = urllib.error.HTTPError("http://x", 500, "boom", {}, None)
    with patch("infisical_client.urllib.request.urlopen", side_effect=error):
        assert infisical_client._get_json("http://x") is None


def test_list_folders_returns_names():
    response = {
        "folders": [
            {"name": "hestia"},
            {"name": "telegram"},
            {"not": "a dict"},
        ]
    }
    with patch("infisical_client._get_json", return_value=response):
        assert infisical_client.list_folders("at") == ["hestia", "telegram"]


def test_list_secrets_at_path_returns_list():
    secrets = [{"secretKey": "K1"}]
    with patch("infisical_client._get_json", return_value={"secrets": secrets}):
        assert infisical_client.list_secrets_at_path("at", "/") == secrets


def test_list_secrets_at_path_non_list_returns_empty():
    with patch("infisical_client._get_json", return_value={"secrets": "nope"}):
        assert infisical_client.list_secrets_at_path("at", "/") == []


def test_get_access_token_login_returns_none():
    infisical_client.reset()
    try:
        with (
            patch("infisical_client.mint_service_account_token", return_value="jwt"),
            patch("infisical_client.kubernetes_login", return_value=None),
        ):
            assert infisical_client.get_access_token() is None
    finally:
        infisical_client.reset()


def test_get_access_token_response_without_token():
    infisical_client.reset()
    try:
        with (
            patch("infisical_client.mint_service_account_token", return_value="jwt"),
            patch(
                "infisical_client.kubernetes_login",
                return_value={"expiresIn": 2592000},
            ),
        ):
            assert infisical_client.get_access_token() is None
    finally:
        infisical_client.reset()


def test_get_access_token_non_int_expires_in():
    infisical_client.reset()
    try:
        with (
            patch("infisical_client.mint_service_account_token", return_value="jwt"),
            patch(
                "infisical_client.kubernetes_login",
                return_value={"accessToken": "at", "expiresIn": "soon"},
            ),
        ):
            assert infisical_client.get_access_token() == "at"
    finally:
        infisical_client.reset()
