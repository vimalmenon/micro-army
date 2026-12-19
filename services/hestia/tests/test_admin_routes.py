import asyncio
import logging
from collections import Counter
from datetime import datetime, timezone
from unittest.mock import AsyncMock, call, patch

import admin_routes
import pytest
from auth import cognito
from auth.dependencies import require_admin_strict
from config import settings
from fastapi import HTTPException
from fastapi.routing import APIRoute
from sophia_models import CreateUserRequest
from sophia_routes import create_admin_user_route
from sophia_routes import router as sophia_router

ADMIN_REQUESTS = [
    ("GET", "/admin/users", None, "list_users"),
    ("POST", "/admin/users", {"email": "a@b.com"}, "create_user"),
    ("DELETE", "/admin/users/alice", None, "delete_user"),
    ("GET", "/admin/roles", None, "list_groups"),
    ("POST", "/admin/users/alice/roles/Admin", None, "add_user_to_group"),
    ("DELETE", "/admin/users/alice/roles/Admin", None, "remove_user_from_group"),
]


def test_admin_router_mounted_under_expected_prefix(app):
    assert admin_routes.router.prefix == "/admin"
    routes = Counter(
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods - {"HEAD"}
    )
    assert routes.keys() >= {
        ("GET", "/admin/users"),
        ("POST", "/admin/users"),
        ("DELETE", "/admin/users/{username}"),
        ("GET", "/admin/roles"),
        ("POST", "/admin/users/{username}/roles/{role}"),
        ("DELETE", "/admin/users/{username}/roles/{role}"),
    }
    assert [route for route, count in routes.items() if count > 1] == []


def test_admin_paths_do_not_conflict_with_sophia_routes():
    sophia_paths = {
        (method, route.path)
        for route in sophia_router.routes
        for method in getattr(route, "methods", ())
    }
    assert {key for key in sophia_paths if key[1].startswith("/admin")} == {
        ("GET", "/admin/users"),
        ("POST", "/admin/users"),
        ("POST", "/admin/users/{username}/roles/{role}"),
        ("DELETE", "/admin/users/{username}"),
    }
    admin_paths = {
        (method, route.path)
        for route in admin_routes.router.routes
        for method in getattr(route, "methods", ())
    }
    assert sophia_paths.isdisjoint(admin_paths)
    assert len(admin_routes.router.routes) >= 2


@pytest.mark.parametrize("method,path,body,wrapper", ADMIN_REQUESTS)
def test_admin_routes_reject_missing_credentials_and_non_admins(
    client, non_admin_headers, method, path, body, wrapper
):
    with patch.object(admin_routes, wrapper) as upstream:
        assert client.request(method, path, json=body).status_code == 401
        response = client.request(method, path, headers=non_admin_headers, json=body)
        assert response.status_code == 403
    upstream.assert_not_awaited()


def test_require_admin_strict_fails_closed_without_cognito(
    client, headers, monkeypatch
):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(settings, "cognito_app_client_id", "")

    for method, path, body, wrapper in ADMIN_REQUESTS:
        if method == "GET":
            with patch.object(admin_routes, wrapper, return_value={}):
                response = client.get(path)
            assert response.status_code == 200
            assert response.json() == {"items": [], "total": 0}
            continue
        with patch.object(admin_routes, wrapper) as upstream:
            response = client.request(method, path, headers=headers, json=body)
        assert response.status_code == 403
        assert "Cognito" in response.json()["detail"]
        upstream.assert_not_awaited()


@pytest.mark.parametrize("configured,status_code", [(False, 403), (True, 401)])
def test_require_admin_strict_without_credentials(
    monkeypatch, _cognito_configured, configured, status_code
):
    if not configured:
        monkeypatch.setattr(settings, "cognito_app_client_id", "")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin_strict(None))
    assert exc.value.status_code == status_code


def test_list_users_maps_cognito_response(client, admin_headers):
    created = datetime(2026, 1, 2, tzinfo=timezone.utc)
    modified = datetime(2026, 1, 3, tzinfo=timezone.utc)
    raw = {
        "Username": "alice",
        "Attributes": [{"Name": "email", "Value": "alice@example.com"}],
        "UserStatus": "CONFIRMED",
        "Enabled": True,
        "UserCreateDate": created,
        "UserLastModifiedDate": modified,
    }
    with patch.object(
        admin_routes, "list_users", return_value={"Users": [raw]}
    ) as upstream:
        response = client.get("/admin/users", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "username": "alice",
                "email": "alice@example.com",
                "status": "CONFIRMED",
                "enabled": True,
                "groups": [],
                "created_at": created.isoformat(),
                "last_modified_at": modified.isoformat(),
            }
        ],
        "total": 1,
    }
    upstream.assert_awaited_once_with()


@pytest.mark.parametrize("handler", [admin_routes.post_user, create_admin_user_route])
def test_create_user_fail_soft_result_stops_group_assignment(handler):
    body = CreateUserRequest(email="a@b.com", groups=["Admin"])
    with (
        patch.object(admin_routes, "create_user", return_value={}),
        patch.object(admin_routes, "add_user_to_group") as add,
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(handler(body))

    assert exc.value.status_code == 502
    add.assert_not_awaited()


@pytest.mark.parametrize(
    "body,password,groups",
    [
        ({}, None, []),
        (
            {
                "temporary_password": "Temp-123!",
                "groups": ["Admin", "operators"],
                "message_action": "SUPPRESS",
            },
            "Temp-123!",
            ["Admin", "operators"],
        ),
    ],
)
def test_create_user_applies_groups(client, admin_headers, body, password, groups):
    email = "new@example.com"
    raw = {
        "User": {
            "Username": "cognito-username",
            "Attributes": [{"Name": "email", "Value": email}],
            "UserStatus": "FORCE_CHANGE_PASSWORD",
            "Enabled": True,
        }
    }
    with (
        patch.object(admin_routes, "create_user", return_value=raw) as create,
        patch.object(admin_routes, "add_user_to_group") as add,
    ):
        response = client.post(
            "/admin/users", json={"email": email, **body}, headers=admin_headers
        )
    assert response.status_code == 201
    assert response.json() == {
        "username": "cognito-username",
        "email": email,
        "status": "FORCE_CHANGE_PASSWORD",
        "enabled": True,
        "groups": groups,
        "created_at": None,
        "last_modified_at": None,
    }
    create.assert_awaited_once_with(email, password, "SUPPRESS")
    assert add.await_args_list == [call("cognito-username", group) for group in groups]


def test_delete_user_returns_deleted(client, admin_headers):
    with patch.object(admin_routes, "delete_user", return_value={}) as upstream:
        response = client.delete("/admin/users/alice", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"username": "alice", "deleted": True}
    upstream.assert_awaited_once_with("alice")


def test_list_roles_maps_groups(client, admin_headers):
    created = datetime(2026, 1, 2, tzinfo=timezone.utc)
    modified = datetime(2026, 1, 3, tzinfo=timezone.utc)
    raw = {
        "GroupName": "Admin",
        "Description": "Admins",
        "Precedence": 1,
        "CreationDate": created,
        "LastModifiedDate": modified,
    }
    with patch.object(
        admin_routes, "list_groups", return_value={"Groups": [raw]}
    ) as upstream:
        response = client.get("/admin/roles", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "group_name": "Admin",
                "description": "Admins",
                "precedence": 1,
                "created_at": created.isoformat(),
                "last_modified_at": modified.isoformat(),
            }
        ],
        "total": 1,
    }
    upstream.assert_awaited_once_with()


@pytest.mark.parametrize(
    "method,wrapper,action",
    [
        ("POST", "add_user_to_group", "add"),
        ("DELETE", "remove_user_from_group", "remove"),
    ],
)
def test_role_assignment_add_and_remove(client, admin_headers, method, wrapper, action):
    with patch.object(admin_routes, wrapper, return_value={}) as upstream:
        response = client.request(
            method, "/admin/users/alice/roles/Admin", headers=admin_headers
        )
    assert response.status_code == 200
    assert response.json() == {"username": "alice", "role": "Admin", "action": action}
    upstream.assert_awaited_once_with("alice", "Admin")


@pytest.mark.parametrize("method,path,body,wrapper", ADMIN_REQUESTS)
def test_admin_routes_map_upstream_errors_to_502(
    client, admin_headers, method, path, body, wrapper
):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))
    with patch.object(admin_routes, wrapper, upstream):
        response = client.request(method, path, headers=admin_headers, json=body)
    if (method, path) == ("GET", "/admin/users"):
        assert response.status_code == 200
        assert response.json() == {"items": [], "total": 0}
        upstream.assert_awaited_once()
        return
    assert response.status_code == 502
    assert response.json()["detail"] == "Cognito admin operation failed: cognito down"
    upstream.assert_awaited_once()


@pytest.mark.parametrize(
    "wrapper,method,args,kwargs,expected",
    [
        (cognito.list_users, "list_users", (), {}, {"Limit": 60}),
        (
            cognito.list_users,
            "list_users",
            (),
            {"limit": 10, "next_token": "tok"},
            {"Limit": 10, "PaginationToken": "tok"},
        ),
        (
            cognito.create_user,
            "admin_create_user",
            ("a@b.com", "Temp-123!", "RESEND"),
            {},
            {
                "Username": "a@b.com",
                "UserAttributes": [{"Name": "email", "Value": "a@b.com"}],
                "MessageAction": "RESEND",
                "TemporaryPassword": "Temp-123!",
            },
        ),
        (
            cognito.create_user,
            "admin_create_user",
            ("a@b.com",),
            {},
            {
                "Username": "a@b.com",
                "UserAttributes": [{"Name": "email", "Value": "a@b.com"}],
                "MessageAction": "SUPPRESS",
            },
        ),
        (
            cognito.delete_user,
            "admin_delete_user",
            ("alice",),
            {},
            {"Username": "alice"},
        ),
        (
            cognito.add_user_to_group,
            "admin_add_user_to_group",
            ("alice", "Admin"),
            {},
            {"Username": "alice", "GroupName": "Admin"},
        ),
        (
            cognito.remove_user_from_group,
            "admin_remove_user_from_group",
            ("alice", "Admin"),
            {},
            {"Username": "alice", "GroupName": "Admin"},
        ),
    ],
)
def test_cognito_admin_wrappers(
    _cognito_configured, wrapper, method, args, kwargs, expected
):
    with patch.object(cognito, "_admin_client") as factory:
        sdk_method = getattr(factory.return_value, method)
        sdk_method.return_value = {"ResponseMetadata": {"HTTPStatusCode": 200}}
        result = asyncio.run(wrapper(*args, **kwargs))
    if wrapper is cognito.list_users:
        assert result == sdk_method.return_value.get("Users", [])
    else:
        assert result is sdk_method.return_value
    sdk_method.assert_called_once_with(UserPoolId="us-east-1_TESTPOOL", **expected)


def test_admin_wrapper_requires_pool_id(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    with patch.object(cognito, "_admin_client") as factory:
        with pytest.raises(RuntimeError, match="cognito_user_pool_id"):
            asyncio.run(cognito.list_users())
    factory.assert_not_called()


def test_admin_wrapper_requires_boto3(monkeypatch):
    monkeypatch.setattr(cognito, "boto3", None)
    with pytest.raises(RuntimeError, match="boto3"):
        cognito._admin_client()


def test_admin_client_uses_boto3(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.setattr(settings, "cognito_region", "us-east-1")
    with patch.object(cognito, "boto3", new_callable=MagicMock) as boto3:
        assert cognito._admin_client() is boto3.client.return_value
        boto3.client.assert_called_once_with("cognito-idp", region_name="us-east-1")


def test_auth_dependencies_user_admin_paths(_cognito_configured, monkeypatch):
    from auth.cognito import CognitoClaims
    from auth.dependencies import optional_user, require_admin, require_user
    from fastapi.security import HTTPAuthorizationCredentials

    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")
    admin = CognitoClaims(
        sub="u", email="a@b.com", cognito_groups=["Admin"], token_use="access"
    )
    with patch("auth.dependencies.verifier.verify", AsyncMock(return_value=admin)):
        claims = asyncio.run(require_user(creds))
        assert claims is not None and claims.email == "a@b.com"
        claims2 = asyncio.run(require_admin(creds))
        assert claims2 is not None and claims2.cognito_groups == ["Admin"]
        assert asyncio.run(optional_user(creds)) == claims

    with patch(
        "auth.dependencies.verifier.verify", AsyncMock(side_effect=ValueError("bad"))
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_user(creds))
        assert exc.value.status_code == 401
        assert asyncio.run(optional_user(creds)) is None

    non_admin = CognitoClaims(sub="u", cognito_groups=[], token_use="access")
    with patch("auth.dependencies.verifier.verify", AsyncMock(return_value=non_admin)):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_admin(creds))
        assert exc.value.status_code == 403

    for dependency in (require_user, require_admin):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(dependency(None))
        assert exc.value.status_code == 401

    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(settings, "cognito_app_client_id", "")
    assert asyncio.run(require_user(None)) is None
    assert asyncio.run(require_admin(None)) is None
    assert asyncio.run(optional_user(None)) is None


def test_require_internal_branches(monkeypatch):
    from auth.dependencies import require_internal

    monkeypatch.setattr(settings, "api_key", "secret-key")
    assert asyncio.run(require_internal(x_api_key="secret-key")) is None
    for key in ("wrong", None):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_internal(x_api_key=key))
        assert exc.value.status_code == 401

    monkeypatch.setattr(settings, "api_key", "")
    for key in ("", "secret-key"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_internal(x_api_key=key))
        assert exc.value.status_code == 401


def test_build_roles_response_maps_cognito_groups():
    raw = {
        "GroupName": "operators",
        "Description": "Service operators",
        "Precedence": 10,
        "CreationDate": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "LastModifiedDate": datetime(2026, 1, 2, tzinfo=timezone.utc),
    }
    upstream = AsyncMock(return_value={"Groups": [raw]})

    with patch.object(admin_routes, "list_groups", upstream):
        result = asyncio.run(admin_routes.build_roles_response())

    assert isinstance(result, admin_routes.GroupListResponse)
    assert result.model_dump() == {
        "items": [
            {
                "group_name": "operators",
                "description": "Service operators",
                "precedence": 10,
                "created_at": "2026-01-01T00:00:00+00:00",
                "last_modified_at": "2026-01-02T00:00:00+00:00",
            }
        ],
        "total": 1,
    }
    upstream.assert_awaited_once_with()


def test_get_roles_delegates_to_build_roles_response(client, admin_headers):
    expected = admin_routes.GroupListResponse(
        items=[
            admin_routes.GroupListItem(
                group_name="Admin", description="Admins", precedence=1
            )
        ],
        total=1,
    )
    helper = AsyncMock(return_value=expected)

    with patch.object(admin_routes, "build_roles_response", helper):
        response = client.get("/admin/roles", headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "group_name": "Admin",
                "description": "Admins",
                "precedence": 1,
                "created_at": None,
                "last_modified_at": None,
            }
        ],
        "total": 1,
    }
    helper.assert_awaited_once_with()


def test_get_roles_logs_upstream_error_and_returns_graceful_502(
    client, admin_headers, caplog
):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))

    with caplog.at_level(logging.ERROR, logger="admin_routes"):
        with patch.object(admin_routes, "list_groups", upstream):
            response = client.get("/admin/roles", headers=admin_headers)

    assert response.status_code == 502
    assert response.json()["detail"] == "Cognito admin operation failed: cognito down"
    assert "Cognito admin list roles failed: cognito down" in caplog.text
    upstream.assert_awaited_once_with()
