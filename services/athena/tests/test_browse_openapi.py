import inspect

import main
from auth import openapi as auth_openapi
from config import settings


def _configure_cognito(monkeypatch) -> None:
    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
    monkeypatch.setattr(settings, "cognito_app_client_id", "test-client-id")
    monkeypatch.setattr(settings, "cognito_region", "us-east-1")
    monkeypatch.setattr(
        settings, "cognito_hosted_ui_domain", "test.auth.us-east-1.amazoncognito.com"
    )


def test_openapi_module_imports_cleanly():
    assert callable(auth_openapi.inject_browse_security)
    assert auth_openapi.BROWSE_ENDPOINT_PATHS == (
        "/wiki/knowledge",
        "/wiki/knowledge/{entry_id}",
    )


def test_browse_routes_registered_as_async_get_handlers():
    routes = {route.path: route for route in main.app.routes if "GET" in route.methods}
    assert routes["/wiki/knowledge"].endpoint is main.browse_knowledge
    assert routes["/wiki/knowledge/{entry_id}"].endpoint is main.get_knowledge_entry
    assert inspect.iscoroutinefunction(main.browse_knowledge)
    assert inspect.iscoroutinefunction(main.get_knowledge_entry)


def test_openapi_schema_includes_browse_paths_under_cognito_scheme(monkeypatch):
    _configure_cognito(monkeypatch)
    main.app.openapi_schema = None
    schema = main.custom_openapi()

    for path in ("/wiki/knowledge", "/wiki/knowledge/{entry_id}"):
        assert path in schema["paths"]
        operation = schema["paths"][path]["get"]
        assert {"CognitoOAuth2": ["openid", "email", "profile"]} in operation[
            "security"
        ]
        assert operation["tags"] == ["knowledge"]

    scheme = schema["components"]["securitySchemes"]["CognitoOAuth2"]
    assert scheme["type"] == "oauth2"
    assert "authorizationCode" in scheme["flows"]


def test_browse_security_injected_even_when_cognito_unconfigured(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(settings, "cognito_app_client_id", "")
    monkeypatch.setattr(settings, "cognito_hosted_ui_domain", "")
    schema = {"paths": {}}

    result = auth_openapi.inject_browse_security(schema)

    assert "CognitoOAuth2" in result["components"]["securitySchemes"]
    for path in auth_openapi.BROWSE_ENDPOINT_PATHS:
        assert result["paths"][path]["get"]["security"] == [
            {"CognitoOAuth2": ["openid", "email", "profile"]}
        ]
