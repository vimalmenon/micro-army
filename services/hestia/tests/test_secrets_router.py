from unittest.mock import patch

import secrets_routes
from auth.dependencies import require_admin
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

SECRETS_PATH = "/api/v1/secrets"


def _dependency_calls(dependant: Dependant):
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _dependency_calls(dependency)


def test_secrets_router_registered_in_app(app):
    routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == SECRETS_PATH
        and "GET" in route.methods
    ]
    assert len(routes) == 1


def test_every_secrets_route_depends_on_require_admin(app):
    routes = [
        *secrets_routes.router.routes,
        *(
            route
            for route in app.routes
            if route.path == SECRETS_PATH or route.path.startswith(f"{SECRETS_PATH}/")
        ),
    ]
    for route in routes:
        assert isinstance(route, APIRoute)
        assert require_admin in _dependency_calls(route.dependant), route.path


def test_secrets_router_prefix_and_tags():
    assert secrets_routes.router.prefix == "/api/v1"
    assert "secrets" in secrets_routes.router.tags


def test_secrets_browser_requires_admin(client, admin_headers):
    payload = {"secrets": [], "count": 0}
    with patch("secrets_routes.list_secrets_browser", return_value=payload) as browse:
        assert client.get(SECRETS_PATH).status_code == 401
        browse.assert_not_called()

        response = client.get(SECRETS_PATH, headers=admin_headers)
        assert response.status_code == 200
        assert response.json() == payload
        browse.assert_called_once_with()
