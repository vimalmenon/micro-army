import main
from auth.dependencies import require_admin, require_admin_strict
from fastapi.routing import APIRoute


def _has_dependency(dependant, dependency):
    return dependant.call is dependency or any(
        _has_dependency(child, dependency) for child in dependant.dependencies
    )


def test_main_imports_require_admin_strict():
    assert main.require_admin_strict is require_admin_strict


def test_user_role_routes_enforce_strict_vs_admin_dependencies():
    routes = {
        (method, route.path): route.dependant
        for route in main.app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    destructive_routes = (
        ("POST", "/admin/users"),
        ("POST", "/admin/users/{username}/roles/{role}"),
        ("DELETE", "/admin/users/{username}"),
        ("DELETE", "/admin/users/{username}/roles/{role}"),
    )
    for route in destructive_routes:
        assert _has_dependency(routes[route], require_admin_strict), route

    for route in (("GET", "/admin/users"), ("GET", "/admin/roles")):
        assert _has_dependency(routes[route], require_admin), route
        assert not _has_dependency(routes[route], require_admin_strict), route
