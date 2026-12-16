from unittest.mock import patch

import pytest
from athena_client import UpstreamError

INTEGRATIONS = "/api/v1/integrations"
WEBPUSH = f"{INTEGRATIONS}/webpush"


@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        ("GET", INTEGRATIONS, {}),
        ("PATCH", WEBPUSH, {"json": {"enabled": False}}),
        ("POST", f"{WEBPUSH}/test", {}),
    ],
)
@pytest.mark.parametrize(
    ("headers_fixture", "status"),
    [(None, 401), ("non_admin_headers", 403)],
)
def test_integration_endpoints_require_admin(
    client, _cognito_configured, request, method, path, kwargs, headers_fixture, status
):
    headers = request.getfixturevalue(headers_fixture) if headers_fixture else {}
    assert client.request(method, path, headers=headers, **kwargs).status_code == status


def test_admin_list_integrations(client, admin_headers):
    record = {"id": "webpush", "name": "Web Push", "type": "webpush", "enabled": True}
    with patch("integration_routes.list_integrations", return_value=[record]) as ls:
        response = client.get(INTEGRATIONS, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                **record,
                "config": {},
                "description": "",
                "created_at": None,
                "updated_at": None,
                "updated_by": None,
            }
        ]
    }
    ls.assert_awaited_once_with()


@pytest.mark.parametrize("enabled", [True, False])
def test_admin_enable_disable_applies_state(client, admin_headers, enabled):
    actor = "vimal.webs@gmail.com"
    record = {"id": "webpush", "enabled": enabled, "updated_by": actor}
    with patch(
        "integration_routes.set_integration_enabled", return_value=record
    ) as set_:
        response = client.patch(
            WEBPUSH, headers=admin_headers, json={"enabled": enabled}
        )

    assert response.status_code == 200
    assert response.json()["id"] == "webpush"
    assert response.json()["enabled"] is enabled
    assert response.json()["updated_by"] == actor
    set_.assert_awaited_once_with("webpush", enabled, actor=actor)


def test_admin_integration_test_returns_result(client, admin_headers):
    result = {
        "integration_id": "webpush",
        "success": True,
        "message": "1 sent, 0 failed",
        "details": {"sent": 1, "failed": 0, "results": []},
        "tested_at": "2026-12-16T00:00:00+00:00",
    }
    with patch("integration_routes.test_integration", return_value=result) as send:
        response = client.post(f"{WEBPUSH}/test", headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == result
    send.assert_awaited_once_with("webpush")


@pytest.mark.parametrize(
    ("method", "path", "kwargs", "store_function"),
    [
        ("GET", INTEGRATIONS, {}, "list_integrations"),
        (
            "PATCH",
            f"{INTEGRATIONS}/nope",
            {"json": {"enabled": False}},
            "set_integration_enabled",
        ),
        ("POST", f"{INTEGRATIONS}/nope/test", {}, "test_integration"),
    ],
)
def test_integration_endpoints_map_upstream_error(
    client, admin_headers, method, path, kwargs, store_function
):
    with patch(
        f"integration_routes.{store_function}", side_effect=UpstreamError("clio down")
    ):
        response = client.request(method, path, headers=admin_headers, **kwargs)

    assert response.status_code == 502
    assert response.json() == {"detail": "clio down"}


@pytest.mark.parametrize(
    ("method", "suffix", "kwargs", "store_function"),
    [
        ("PATCH", "", {"json": {"enabled": False}}, "set_integration_enabled"),
        ("POST", "/test", {}, "test_integration"),
    ],
)
def test_unknown_integration_returns_404(
    client, admin_headers, method, suffix, kwargs, store_function
):
    message = "unknown integration: nope"
    with patch(f"integration_routes.{store_function}", side_effect=ValueError(message)):
        response = client.request(
            method, f"{INTEGRATIONS}/nope{suffix}", headers=admin_headers, **kwargs
        )

    assert response.status_code == 404
    assert response.json() == {"detail": message}
