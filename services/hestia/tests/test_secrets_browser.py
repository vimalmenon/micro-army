"""Tests for Infisical secret browsing and client helpers."""

from unittest.mock import MagicMock, patch

import infisical_client
import secrets_browser


def _template_crd(keys, namespace="microservices", secret="some-secret"):
    return {
        "spec": {
            "managedSecretReference": {
                "secretNamespace": namespace,
                "secretName": secret,
                "template": {
                    "data": {
                        key: '{{ (index . "%s").Value }}' % key for key in keys
                    }
                },
            }
        }
    }


def _path_crd(path, namespace="microservices", secret="some-secret"):
    return {
        "spec": {
            "managedSecretReference": {
                "secretNamespace": namespace,
                "secretName": secret,
            },
            "authentication": {
                "kubernetesAuth": {"secretsScope": {"secretsPath": path}}
            },
        }
    }


def test_mask_value_always_returns_fixed_mask():
    assert secrets_browser.mask_value("super-secret-123") == secrets_browser.MASK


def test_parse_template_keys_extracts_keys():
    assert secrets_browser.parse_template_keys(_template_crd(["REAL_KEY"])) == [
        "REAL_KEY"
    ]


def test_parse_template_keys_no_template_returns_empty():
    assert secrets_browser.parse_template_keys({"spec": {}}) == []


def test_build_usage_map_template_crd_maps_keys():
    usage = secrets_browser.build_usage_map([_template_crd(["K1", "K2"])])
    expected = {"namespace": "microservices", "secret": "some-secret"}

    assert usage["K1"] == [expected]
    assert usage["K2"] == [expected]


def test_build_usage_map_no_template_maps_path():
    consumer = {"namespace": "microservices", "secret": "some-secret"}

    assert secrets_browser.build_usage_map([_path_crd("/hestia")]) == {
        "/hestia": [consumer]
    }


def test_build_usage_map_appends_multiple_consumers():
    crds = [
        _template_crd(["K1"], secret="first"),
        _template_crd(["K1"], secret="second"),
    ]

    assert len(secrets_browser.build_usage_map(crds)["K1"]) == 2


def test_list_secrets_browser_masks_and_merges():
    secrets = [
        {
            "secretKey": "B",
            "secretPath": "/z",
            "type": "shared",
            "version": 2,
            "updatedAt": "today",
            "secretComment": "comment",
            "secretValue": "secret-b",
        },
        {"secretKey": "A", "secretPath": "/a", "secretValue": "secret-a"},
    ]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=secrets),
        patch(
            "secrets_browser.infisical_client.list_secret_crds",
            return_value=[_template_crd(["B"])],
        ),
    ):
        result = secrets_browser.list_secrets_browser()

    assert result["count"] == 2
    assert result["by_path"] == {"/a": 1, "/z": 1}
    assert [(item["path"], item["key"]) for item in result["secrets"]] == [
        ("/a", "A"),
        ("/z", "B"),
    ]
    assert all(
        item["masked_value"] == secrets_browser.MASK for item in result["secrets"]
    )
    assert result["secrets"][0]["value_length"] == len("secret-a")
    assert result["secrets"][1]["used_by"] == [
        {"namespace": "microservices", "secret": "some-secret"}
    ]


def test_list_secrets_browser_handles_non_numeric_version():
    secrets = [
        {"secretKey": "numeric", "version": "1", "secretValue": ""},
        {"secretKey": "invalid", "version": "latest", "secretValue": ""},
    ]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=secrets),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=[]),
    ):
        items = secrets_browser.list_secrets_browser()["secrets"]

    assert {item["key"]: item["version"] for item in items} == {
        "invalid": 0,
        "numeric": 1,
    }


def test_list_secrets_browser_usage_union_key_and_path():
    secret = {"secretKey": "K1", "secretPath": "/hestia", "secretValue": "value"}
    crds = [
        _template_crd(["K1"], secret="by-key"),
        _path_crd("/hestia", secret="by-path"),
        _template_crd(["K1"], secret="by-key"),
    ]

    with (
        patch("secrets_browser.infisical_client.list_all_secrets", return_value=[secret]),
        patch("secrets_browser.infisical_client.list_secret_crds", return_value=crds),
    ):
        item = secrets_browser.list_secrets_browser()["secrets"][0]

    assert item["used_by"] == [
        {"namespace": "microservices", "secret": "by-key"},
        {"namespace": "microservices", "secret": "by-path"},
    ]


def test_mint_service_account_token_returns_token():
    with (
        patch(
            "infisical_client._build_headers",
            return_value={"Authorization": "Bearer hestia"},
        ),
        patch(
            "infisical_client._post_json",
            return_value={"status": {"token": "jwt123"}},
        ),
    ):
        assert infisical_client.mint_service_account_token() == "jwt123"


def test_mint_service_account_token_no_headers_returns_none():
    with patch("infisical_client._build_headers", return_value=None):
        assert infisical_client.mint_service_account_token() is None


def test_kubernetes_login_returns_response():
    with patch("infisical_client._post_json", return_value={"accessToken": "at"}):
        assert infisical_client.kubernetes_login("jwt")["accessToken"] == "at"


def test_get_access_token_caches_single_login():
    infisical_client.reset()
    try:
        with (
            patch("infisical_client.mint_service_account_token", return_value="jwt"),
            patch(
                "infisical_client.kubernetes_login",
                return_value={"accessToken": "at", "expiresIn": 2592000},
            ) as login,
        ):
            assert infisical_client.get_access_token() == "at"
            assert infisical_client.get_access_token() == "at"
            login.assert_called_once_with("jwt")
    finally:
        infisical_client.reset()


def test_get_access_token_returns_none_when_mint_fails():
    infisical_client.reset()
    try:
        with patch("infisical_client.mint_service_account_token", return_value=None):
            assert infisical_client.get_access_token() is None
    finally:
        infisical_client.reset()


def test_list_all_secrets_collects_root_and_folders():
    by_path = {
        "/": [{"secretKey": "root"}],
        "/hestia": [{"secretKey": "hestia"}],
        "/telegram": [{"secretKey": "telegram"}],
    }
    list_at_path = MagicMock(side_effect=lambda token, path: list(by_path[path]))

    with (
        patch("infisical_client.get_access_token", return_value="at"),
        patch("infisical_client.list_folders", return_value=["hestia", "telegram"]),
        patch("infisical_client.list_secrets_at_path", list_at_path),
    ):
        result = infisical_client.list_all_secrets()

    assert result == by_path["/"] + by_path["/hestia"] + by_path["/telegram"]
    assert [call.args for call in list_at_path.call_args_list] == [
        ("at", "/"),
        ("at", "/hestia"),
        ("at", "/telegram"),
    ]


def test_list_all_secrets_no_token_returns_empty():
    with patch("infisical_client.get_access_token", return_value=None):
        assert infisical_client.list_all_secrets() == []


def test_list_secret_crds_returns_items():
    items = [{"metadata": {"name": "x"}}]

    with (
        patch(
            "infisical_client._build_headers",
            return_value={"Authorization": "Bearer hestia"},
        ),
        patch("infisical_client._get_json", return_value={"items": items}),
    ):
        assert infisical_client.list_secret_crds() == items


def test_list_secret_crds_no_headers_returns_empty():
    with patch("infisical_client._build_headers", return_value=None):
        assert infisical_client.list_secret_crds() == []
