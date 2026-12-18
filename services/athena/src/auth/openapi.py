"""OpenAPI / Swagger UI security scheme for Cognito OAuth2."""

from __future__ import annotations

from typing import Any

from fastapi.security import OAuth2AuthorizationCodeBearer

from config import settings


def _build_cognito_domain() -> str | None:
    """Build the Cognito Hosted UI domain, falling back to convention."""
    if settings.cognito_hosted_ui_domain:
        return settings.cognito_hosted_ui_domain
    if settings.cognito_user_pool_id:
        region = settings.cognito_region
        pool_id = settings.cognito_user_pool_id
        return f"{pool_id}.auth.{region}.amazoncognito.com"
    return None


def get_oauth2_scheme() -> OAuth2AuthorizationCodeBearer | None:
    """Return an OAuth2 security scheme configured for Cognito.

    Returns ``None`` when Cognito is not configured — Swagger UI won't
    show the Authorize button in developer mode.
    """
    domain = _build_cognito_domain()
    if not domain:
        return None

    return OAuth2AuthorizationCodeBearer(
        authorizationUrl=f"https://{domain}/oauth2/authorize",
        tokenUrl=f"https://{domain}/oauth2/token",
        refreshUrl=f"https://{domain}/oauth2/token",
        scopes={
            "openid": "OpenID Connect identity",
            "email": "Access your email address",
            "profile": "Access your profile information",
        },
    )


def get_swagger_ui_init_oauth() -> dict[str, Any] | None:
    """Return the ``swagger_ui_init_oauth`` dict, or ``None`` if unconfigured."""
    if not settings.cognito_user_pool_id or not settings.cognito_app_client_id:
        return None

    return {
        "clientId": settings.cognito_app_client_id,
        "appName": "CompleteAutomate Wiki",
        "usePkceWithAuthorizationCodeGrant": True,
        "scopes": "openid email profile",
    }


BROWSE_ENDPOINT_PATHS = ("/wiki/knowledge", "/wiki/knowledge/{entry_id}")
BROWSE_SECURITY_SCOPES = ["openid", "email", "profile"]


def _security_scheme_definition(domain: str) -> dict[str, Any]:
    return {
        "type": "oauth2",
        "flows": {
            "authorizationCode": {
                "authorizationUrl": f"https://{domain}/oauth2/authorize",
                "tokenUrl": f"https://{domain}/oauth2/token",
                "refreshUrl": f"https://{domain}/oauth2/token",
                "scopes": {
                    "openid": "OpenID Connect identity",
                    "email": "Access your email address",
                    "profile": "Access your profile information",
                },
            }
        },
    }


def inject_browse_security(
    schema: dict[str, Any], paths: tuple[str, ...] = BROWSE_ENDPOINT_PATHS
) -> dict[str, Any]:
    """Document read-only browse endpoints under CognitoOAuth2 security.

    Mirrors the app-level wiring used for ``/metrics``: the browse operations
    are registered in the generated schema with the Cognito OAuth2 scheme
    applied, ensuring they appear in Swagger UI as authenticated reads.
    """
    domain = _build_cognito_domain() or "cognito-idp.us-east-1.amazonaws.com"
    components = schema.setdefault("components", {})
    schemes = components.setdefault("securitySchemes", {})
    schemes.setdefault("CognitoOAuth2", _security_scheme_definition(domain))
    security = [{"CognitoOAuth2": BROWSE_SECURITY_SCOPES}]
    schema_paths = schema.setdefault("paths", {})
    for path in paths:
        operation = schema_paths.setdefault(path, {}).setdefault(
            "get",
            {
                "tags": ["knowledge"],
                "summary": "Browse knowledge entries",
                "responses": {"200": {"description": "Successful Response"}},
            },
        )
        operation["tags"] = ["knowledge"]
        operation["security"] = security
    return schema


def inject_security_scheme(schema: dict[str, Any]) -> dict[str, Any]:
    """Add the Cognito OAuth2 security scheme to an OpenAPI schema dict.

    Call this from a custom ``openapi()`` function so the Authorize button
    appears in Swagger UI as a global requirement.
    """
    domain = _build_cognito_domain()
    if not domain:
        return schema

    scheme_definition: dict[str, Any] = {
        "type": "oauth2",
        "flows": {
            "authorizationCode": {
                "authorizationUrl": f"https://{domain}/oauth2/authorize",
                "tokenUrl": f"https://{domain}/oauth2/token",
                "refreshUrl": f"https://{domain}/oauth2/token",
                "scopes": {
                    "openid": "OpenID Connect identity",
                    "email": "Access your email address",
                    "profile": "Access your profile information",
                },
            }
        },
    }

    schema.setdefault("components", {})
    schema["components"].setdefault("securitySchemes", {})
    # Only inject if not already present (e.g. from a Depends-based scheme)
    if "CognitoOAuth2" not in schema["components"]["securitySchemes"]:
        schema["components"]["securitySchemes"]["CognitoOAuth2"] = scheme_definition
        schema.setdefault("security", [])
        schema["security"].append({"CognitoOAuth2": ["openid", "email", "profile"]})

    return schema
