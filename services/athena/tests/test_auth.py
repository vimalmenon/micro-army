"""Tests for Cognito auth wiring in athena."""

from fastapi.testclient import TestClient

from auth.openapi import get_swagger_ui_init_oauth
from config import settings
from main import app, custom_openapi


def _configure_cognito(monkeypatch) -> None:
    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
    monkeypatch.setattr(settings, "cognito_app_client_id", "test-client-id")
    monkeypatch.setattr(settings, "cognito_region", "us-east-1")
    monkeypatch.setattr(
        settings, "cognito_hosted_ui_domain", "test.auth.us-east-1.amazoncognito.com"
    )


def test_openapi_includes_cognito_scheme_when_configured(monkeypatch):
    _configure_cognito(monkeypatch)
    app.openapi_schema = None  # reset cache so custom_openapi regenerates
    schema = custom_openapi()
    assert "CognitoOAuth2" in schema["components"]["securitySchemes"]
    assert schema["security"] == [{"CognitoOAuth2": ["openid", "email", "profile"]}]


def test_swagger_oauth_config(monkeypatch):
    _configure_cognito(monkeypatch)
    oauth = get_swagger_ui_init_oauth()
    assert oauth["clientId"] == "test-client-id"
    assert oauth["usePkceWithAuthorizationCodeGrant"] is True
    assert oauth["scopes"] == "openid email profile"


def test_write_route_requires_auth_when_configured(monkeypatch):
    _configure_cognito(monkeypatch)
    with TestClient(app) as c:
        resp = c.post(
            "/wiki",
            json={"id": "x", "title": "T", "content": "C", "tags": []},
        )
        assert resp.status_code == 401


def test_read_route_stays_open(monkeypatch, mock_dynamo_transport):
    _configure_cognito(monkeypatch)
    with TestClient(app) as c:
        resp = c.get("/wiki")
        # Reads are not gated by require_user — the handler runs (mock transport)
        assert resp.status_code == 200
