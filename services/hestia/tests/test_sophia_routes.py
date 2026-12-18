import asyncio
import inspect
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest

import sophia_routes


def test_refresh_suggest_snapshot_passes_limit_20_persists_app_id_key_and_iso_timestamps():
    metadata = {
        "recommendation": "Focus first",
        "focus_mapped": True,
        "total_available": 42,
        "backlog_truncated": True,
    }
    result = {
        **metadata,
        "backlog": [
            {"identifier": f"COM-{i}", "title": f"Story {i}", "priority": 2}
            for i in range(1, 21)
        ],
    }

    with (
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch(
            "sophia_routes.suggest_next", new=AsyncMock(return_value=result)
        ) as suggest,
        patch(
            "sophia_routes.put_item", new=AsyncMock(return_value={"ok": True})
        ) as put_item,
    ):
        summary = asyncio.run(sophia_routes.refresh_suggest_snapshot())

    suggest.assert_awaited_once_with(limit=20)
    put_item.assert_awaited_once()
    assert sophia_routes.SUGGEST_SNAPSHOT_APP == "po"
    assert sophia_routes.SUGGEST_SNAPSHOT_ID == "suggest-next-snapshot"
    assert put_item.await_args.args == ("po", "suggest-next-snapshot")
    kwargs = put_item.await_args.kwargs
    for field in ("created_at", "updated_at", "computed_at"):
        assert datetime.fromisoformat(kwargs[field]).tzinfo is not None
    assert kwargs["created_at"] == kwargs["updated_at"] == kwargs["computed_at"]
    assert {key: kwargs[key] for key in metadata} == metadata
    assert summary == {"ok": True}


@pytest.mark.parametrize(("size", "expected_size"), [(25, 20), (3, 3)])
def test_refresh_suggest_snapshot_preserves_focus_first_order_and_caps_payload_at_20(
    size, expected_size
):
    identifiers = ["COM-9", "COM-3", "VIM-1"] + [f"ADM-{i}" for i in range(22, 0, -1)]
    result = {
        "backlog": [
            {"identifier": identifier, "title": f"Story {identifier}", "priority": 2}
            for identifier in identifiers[:size]
        ],
    }

    with (
        patch("sophia_routes.get_item", new=AsyncMock(return_value=None)),
        patch(
            "sophia_routes.suggest_next", new=AsyncMock(return_value=result)
        ) as suggest,
        patch(
            "sophia_routes.put_item", new=AsyncMock(return_value={"ok": True})
        ) as put_item,
    ):
        asyncio.run(sophia_routes.refresh_suggest_snapshot())

    suggest.assert_awaited_once_with(limit=20)
    put_item.assert_awaited_once()
    backlog = put_item.await_args.kwargs["backlog"]
    assert len(backlog) == expected_size
    assert len(backlog) <= sophia_routes.SUGGEST_SNAPSHOT_LIMIT == 20
    assert [story["identifier"] for story in backlog] == identifiers[:expected_size]
    assert backlog == result["backlog"][:expected_size]


def test_build_focus_backlog_is_module_level_typed_and_documented():
    helper = sophia_routes.build_focus_backlog
    assert callable(helper)
    assert inspect.signature(helper).return_annotation is not inspect.Signature.empty
    assert inspect.getdoc(helper)

    identifiers = [f"COM-{i}" for i in range(25, 0, -1)]
    result = {
        "backlog": [
            {"identifier": identifier, "analysisTruncated": True}
            for identifier in identifiers
        ],
    }

    assert helper(result)["backlog"] == [
        {"identifier": identifier, "analysis_truncated": True}
        for identifier in identifiers[:20]
    ]


# ─── COM-1555 admin role route coverage ───────────────────────────
import asyncio
import logging
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import admin_routes
from auth.cognito import CognitoClaims


def test_admin_role_endpoints_forbid_non_admin_with_asyncmock(
    client, non_admin_headers
):
    with (
        patch.object(admin_routes, "add_user_to_group", AsyncMock()) as add,
        patch.object(admin_routes, "remove_user_from_group", AsyncMock()) as remove,
    ):
        for method in ("post", "delete"):
            url = "/admin/users/alice/roles/Admin"
            assert getattr(client, method)(url).status_code == 401
            response = getattr(client, method)(url, headers=non_admin_headers)
            assert response.status_code == 403
    add.assert_not_awaited()
    remove.assert_not_awaited()


@pytest.mark.parametrize("role", ["superadmin", "root"])
def test_admin_role_invalid_path_role_returns_400_with_asyncio_run(role):
    with (
        patch.object(admin_routes, "add_user_to_group", AsyncMock()) as add,
        patch.object(admin_routes, "remove_user_from_group", AsyncMock()) as remove,
    ):
        for fn in (admin_routes.add_role, admin_routes.remove_role):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(
                    fn("alice", role, claims=None)
                    if fn is admin_routes.remove_role
                    else fn("alice", role)
                )
            assert exc.value.status_code in (400, 404)
            assert "Unknown role" in exc.value.detail
    add.assert_not_awaited()
    remove.assert_not_awaited()


def test_admin_role_self_demotion_guard_rejects_delete_with_asyncio_run():
    claims = CognitoClaims(
        sub="google_admin",
        email="vimal.webs@gmail.com",
        username="google_admin",
        cognito_groups=["Admin"],
        token_use="access",
    )
    with patch.object(admin_routes, "remove_user_from_group", AsyncMock()) as remove:
        for target in ("google_admin", "vimal.webs@gmail.com", "google_admin"):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(admin_routes.remove_role(target, "Admin", claims=claims))
            assert exc.value.status_code in (400, 403)
    remove.assert_not_awaited()


def test_admin_role_fail_soft_upstream_error_returns_502_with_asyncio_run(caplog):
    error = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "add_user_to_group", error),
        patch.object(admin_routes, "remove_user_from_group", error),
        caplog.at_level(logging.ERROR, logger="admin_routes"),
    ):
        for fn in (admin_routes.add_role, admin_routes.remove_role):
            with pytest.raises(HTTPException) as exc:
                if fn is admin_routes.remove_role:
                    asyncio.run(fn("alice", "Admin", claims=None))
                else:
                    asyncio.run(fn("alice", "Admin"))
            assert exc.value.status_code == 502
            assert "Cognito admin operation failed" in exc.value.detail
    assert any("cognito down" in record.getMessage() for record in caplog.records)


def test_delete_admin_user_logs_info_on_success(caplog):
    upstream = AsyncMock(return_value={"ResponseMetadata": {"HTTPStatusCode": 200}})

    with (
        patch.object(admin_routes, "delete_user", upstream),
        caplog.at_level(logging.INFO, logger="sophia_routes"),
    ):
        result = asyncio.run(sophia_routes.delete_admin_user("alice"))

    assert result == {"ResponseMetadata": {"HTTPStatusCode": 200}}
    upstream.assert_awaited_once_with("alice")
    assert any(
        record.levelname == "INFO"
        and record.getMessage() == "Cognito AdminDeleteUser succeeded for alice"
        for record in caplog.records
    )


def test_delete_admin_user_logs_error_and_reraises_on_upstream_failure(caplog):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))

    with (
        patch.object(admin_routes, "delete_user", upstream),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
        pytest.raises(RuntimeError, match="cognito down"),
    ):
        asyncio.run(sophia_routes.delete_admin_user("alice"))

    upstream.assert_awaited_once_with("alice")
    expected = "Cognito AdminDeleteUser failed for alice: cognito down"
    assert any(
        record.levelname == "ERROR" and record.getMessage() == expected
        for record in caplog.records
    )


def test_delete_admin_user_is_typed_and_documented():
    assert inspect.iscoroutinefunction(sophia_routes.delete_admin_user)
    assert sophia_routes.delete_admin_user.__doc__
    signature = inspect.signature(sophia_routes.delete_admin_user)
    assert signature.parameters["username"].annotation is str
    assert signature.return_annotation != inspect.Signature.empty


def test_require_admin_raises_403_for_non_admin(non_admin_headers):
    from fastapi.security import HTTPAuthorizationCredentials

    from auth.dependencies import require_admin

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            require_admin(
                HTTPAuthorizationCredentials(
                    scheme="Bearer", credentials="test-user-token"
                )
            )
        )

    assert exc.value.status_code == 403


def test_admin_roles_get_success_returns_items_wrapper():
    from sophia_models import GroupListResponse

    groups = {
        "Groups": [
            {
                "GroupName": "operators",
                "Description": "Service operators",
                "Precedence": 10,
            }
        ]
    }
    with patch.object(
        admin_routes, "list_groups", AsyncMock(return_value=groups)
    ) as list_groups:
        result = asyncio.run(admin_routes.get_roles())

    assert isinstance(result, GroupListResponse)
    assert result.model_dump() == {
        "items": [
            {
                "group_name": "operators",
                "description": "Service operators",
                "precedence": 10,
                "created_at": None,
                "last_modified_at": None,
            }
        ],
        "total": 1,
    }
    list_groups.assert_awaited_once_with()


def test_assign_admin_role_post_success_with_asyncmock_and_info_log(caplog):
    with (
        patch.object(sophia_routes, "assign_user_role", AsyncMock()) as assign,
        caplog.at_level(logging.INFO, logger="sophia_routes"),
    ):
        result = asyncio.run(sophia_routes.assign_admin_role("alice", "Admin"))

    assert result == {"username": "alice", "role": "Admin", "action": "add"}
    assign.assert_awaited_once_with("alice", "Admin")
    assert "Assigned role Admin to user alice" in caplog.text


def test_remove_role_delete_success_with_asyncmock():
    with patch.object(admin_routes, "remove_user_from_group", AsyncMock()) as remove:
        result = asyncio.run(admin_routes.remove_role("alice", "Admin", claims=None))

    assert result == {"username": "alice", "role": "Admin", "action": "remove"}
    remove.assert_awaited_once_with("alice", "Admin")


def test_assign_admin_role_cognito_failure_is_fail_soft_502(caplog):
    with (
        patch.object(
            sophia_routes,
            "assign_user_role",
            AsyncMock(side_effect=RuntimeError("cognito down")),
        ),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(sophia_routes.assign_admin_role("alice", "Admin"))

    assert exc.value.status_code == 502
    assert "Cognito admin operation failed: cognito down" in exc.value.detail
    assert "Cognito admin add role failed: cognito down" in caplog.text


def test_delete_admin_user_missing_user_raises_clear_404(caplog):
    upstream = AsyncMock(side_effect=RuntimeError("UserNotFoundException"))
    with (
        patch.object(admin_routes, "delete_user", upstream),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(sophia_routes.delete_admin_user("ghost"))
    assert exc.value.status_code == 404
    assert "ghost" in exc.value.detail
    assert "not found" in exc.value.detail.lower()
    assert "Cognito AdminDeleteUser failed for ghost" in caplog.messages[-1]


def test_delete_admin_user_other_upstream_failure_reraises_original():
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "delete_user", upstream),
        pytest.raises(RuntimeError, match="cognito down"),
    ):
        asyncio.run(sophia_routes.delete_admin_user("alice"))


def test_admin_delete_endpoint_success_200_via_asyncio_run():
    success = AsyncMock(return_value={"ResponseMetadata": {"HTTPStatusCode": 200}})
    with patch.object(admin_routes, "delete_user", success):
        result = asyncio.run(admin_routes.remove_user("alice", claims=None))
    assert result.username == "alice"
    assert result.deleted is True
    success.assert_awaited_once_with("alice")


def test_admin_delete_endpoint_non_admin_403_via_asyncio_run(
    _cognito_configured, monkeypatch
):
    from fastapi.security import HTTPAuthorizationCredentials

    from auth.cognito import verifier
    from auth.dependencies import require_admin_strict

    async def _verify(_token: str) -> CognitoClaims:
        return CognitoClaims(
            sub="google_user",
            email="user@example.com",
            cognito_groups=[],
            token_use="access",
        )

    monkeypatch.setattr(verifier, "verify", _verify)
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer", credentials="non-admin-token"
    )
    delete = AsyncMock()
    with patch.object(admin_routes, "delete_user", delete):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_admin_strict(credentials))
    assert exc.value.status_code == 403
    delete.assert_not_awaited()


def test_admin_delete_endpoint_missing_user_404_via_asyncio_run():
    missing = AsyncMock(side_effect=RuntimeError("UserNotFoundException"))
    with patch.object(admin_routes, "delete_user", missing):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_routes.remove_user("ghost", claims=None))
    assert exc.value.status_code == 404
    assert "ghost" in exc.value.detail


def test_admin_delete_endpoint_upstream_failure_via_asyncio_run(caplog):
    failure = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "delete_user", failure),
        caplog.at_level(logging.ERROR, logger="admin_routes"),
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(admin_routes.remove_user("alice", claims=None))
    assert exc.value.status_code == 502
    assert "Cognito admin operation failed: cognito down" in exc.value.detail


def test_admin_delete_success_route_returns_200_and_deleted_body_with_asyncmock(
    client, admin_headers
):
    success = AsyncMock(return_value={"ResponseMetadata": {"HTTPStatusCode": 200}})
    with patch.object(admin_routes, "delete_user", success):
        response = client.delete("/admin/users/alice", headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {"username": "alice", "deleted": True}
    success.assert_awaited_once_with("alice")


def test_admin_user_endpoints_reject_401_and_non_admin_403_via_asyncio_run(
    client, non_admin_headers, _cognito_configured, monkeypatch
):
    from auth.cognito import verifier
    from auth.dependencies import require_admin
    from fastapi.security import HTTPAuthorizationCredentials

    async def _verify(_token: str) -> CognitoClaims:
        return CognitoClaims(
            sub="google_user",
            email="user@example.com",
            cognito_groups=[],
            token_use="access",
        )

    monkeypatch.setattr(verifier, "verify", _verify)
    list_users = AsyncMock(return_value={"Users": []})
    create_user = AsyncMock()
    with (
        patch.object(admin_routes, "list_users", list_users),
        patch.object(admin_routes, "create_user", create_user),
    ):
        for method, url, body in (
            ("GET", "/admin/users", None),
            ("POST", "/admin/users", {"email": "new@example.com"}),
        ):
            assert client.request(method, url, json=body).status_code == 401
            response = client.request(method, url, json=body, headers=non_admin_headers)
            assert response.status_code == 403
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_admin(None))
        assert exc.value.status_code == 401
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_admin(credentials))
        assert exc.value.status_code == 403
    list_users.assert_not_awaited()
    create_user.assert_not_awaited()


def test_admin_user_route_dependencies_require_admin():
    from auth.dependencies import require_admin, require_admin_strict
    from fastapi.routing import APIRoute
    from sophia_routes import router as sophia_router

    for method, dependency in (("GET", require_admin), ("POST", require_admin_strict)):
        route = next(
            route
            for route in sophia_router.routes
            if isinstance(route, APIRoute)
            and route.path == "/admin/users"
            and method in route.methods
        )
        assert any(dep.call is dependency for dep in route.dependant.dependencies)
    assert sophia_routes.list_admin_users.__doc__
    assert sophia_routes.create_admin_user_route.__doc__


def test_admin_users_list_empty_via_asyncio_run():
    listed = AsyncMock(return_value={"Users": []})
    with patch.object(admin_routes, "list_users", listed):
        result = asyncio.run(sophia_routes.list_admin_users())
    assert result.model_dump() == {"items": [], "total": 0}
    listed.assert_awaited_once_with()


def test_admin_users_list_forwards_pagination_token_via_asyncio_run():
    listed = AsyncMock(return_value={"Users": []})
    with patch.object(admin_routes, "list_users", listed):
        result = asyncio.run(sophia_routes.list_admin_users(next_token="page-2"))
    assert result.model_dump() == {"items": [], "total": 0}
    listed.assert_awaited_once_with(next_token="page-2")


def test_admin_users_list_cognito_failure_degrades_via_asyncio_run(caplog):
    listed = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "list_users", listed),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
    ):
        result = asyncio.run(sophia_routes.list_admin_users())
    assert result.model_dump() == {"items": [], "total": 0}
    assert "Cognito admin list users failed: cognito down" in caplog.messages


def test_admin_create_user_duplicate_and_failure_via_asyncio_run(caplog):
    from sophia_models import CreateUserRequest

    body = CreateUserRequest(email="dup@example.com")
    duplicate = AsyncMock(
        side_effect=RuntimeError("UsernameExistsException: User already exists")
    )
    with (
        patch.object(admin_routes, "create_user", duplicate),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(sophia_routes.create_admin_user_route(body))
    assert exc.value.status_code == 409
    assert "already exists" in exc.value.detail
    duplicate.assert_awaited_once()

    failure = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "create_user", failure),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(sophia_routes.create_admin_user_route(body))
    assert exc.value.status_code == 502
    assert "Cognito admin create user failed: cognito down" in caplog.messages
