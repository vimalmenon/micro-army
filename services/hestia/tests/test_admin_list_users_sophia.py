import asyncio
import logging
from unittest.mock import AsyncMock, patch

import admin_routes
import pytest
from auth.dependencies import require_admin
from fastapi.routing import APIRoute
import sophia_routes
from sophia_routes import router as sophia_router


def _list_route():
    return next(
        route
        for route in sophia_router.routes
        if isinstance(route, APIRoute)
        and route.path == "/admin/users"
        and "GET" in route.methods
    )


def test_list_admin_users_route_uses_require_admin():
    route = _list_route()
    assert any(dep.call is require_admin for dep in route.dependant.dependencies)


def test_list_admin_users_returns_items_and_forwards_next_token():
    raw = {"Users": [{"Username": "alice", "Attributes": []}]}
    with patch.object(
        admin_routes, "list_users", AsyncMock(return_value=raw)
    ) as listed:
        result = asyncio.run(sophia_routes.list_admin_users(next_token="tok-1"))
    assert [item.username for item in result.items] == ["alice"]
    assert result.model_dump()["items"][0]["username"] == "alice"
    listed.assert_awaited_once_with(next_token="tok-1")


def test_list_admin_users_fails_soft_with_logged_error(caplog):
    with (
        patch.object(
            admin_routes,
            "list_users",
            AsyncMock(side_effect=RuntimeError("cognito down")),
        ),
        caplog.at_level(logging.ERROR, logger=sophia_routes.__name__),
    ):
        result = asyncio.run(sophia_routes.list_admin_users())
    assert result.model_dump() == {"items": [], "total": 0}
    assert "Cognito admin list users failed: cognito down" in caplog.messages
