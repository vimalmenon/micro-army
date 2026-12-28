"""Read-only client for Infisical secrets and Kubernetes Secret metadata."""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from cluster_nodes import _build_headers, _build_ssl_context
from config import settings

logger = logging.getLogger(__name__)

TOKEN_REQUEST_URL = (
    "https://kubernetes.default.svc/api/v1/namespaces/"
    "microservices/serviceaccounts/infisical-service-account/token"
)
INFISICAL_AUTH_PATH = "/api/v1/auth/kubernetes-auth/login"
INFISICAL_FOLDERS_PATH = "/api/v2/folders"
INFISICAL_SECRETS_PATH = "/api/v3/secrets/raw"
INFISICAL_SECRETS_CRD_URL = (
    "https://kubernetes.default.svc/apis/secrets.infisical.com/v1alpha1/"
    "infisicalsecrets"
)

_access_token_cache: tuple[str, float] | None = None


def _post_json(
    url: str,
    payload: dict,
    headers: dict[str, str] | None = None,
    context=None,
) -> dict | None:
    request_headers = {"Content-Type": "application/json"}
    if headers:
        request_headers.update(headers)

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers=request_headers,
        method="POST",
    )
    try:
        response = urllib.request.urlopen(request, context=context, timeout=10)
        return json.loads(response.read())
    except urllib.error.HTTPError as error:
        logger.warning("POST %s returned %s: %s", url, error.code, error.reason)
    except urllib.error.URLError as error:
        logger.warning("POST %s unreachable: %s", url, error.reason)
    except Exception:
        logger.warning("Unexpected error posting to %s", url, exc_info=True)
    return None


def _get_json(
    url: str,
    token: str | None = None,
    context=None,
) -> dict | None:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(request, context=context, timeout=10)
        return json.loads(response.read())
    except urllib.error.HTTPError as error:
        logger.warning("GET %s returned %s: %s", url, error.code, error.reason)
    except urllib.error.URLError as error:
        logger.warning("GET %s unreachable: %s", url, error.reason)
    except Exception:
        logger.warning("Unexpected error fetching %s", url, exc_info=True)
    return None


def mint_service_account_token() -> str | None:
    """Mint a short-lived token for the Infisical service account."""
    headers = _build_headers()
    if not headers:
        logger.warning("No Kubernetes service account token available")
        return None

    payload = {
        "apiVersion": "authentication.k8s.io/v1",
        "kind": "TokenRequest",
        "spec": {"expirationSeconds": 3600},
    }
    response = _post_json(
        TOKEN_REQUEST_URL,
        payload,
        headers=headers,
        context=_build_ssl_context(),
    )
    return response.get("status", {}).get("token") if response else None


def kubernetes_login(jwt: str) -> dict | None:
    """Exchange a Kubernetes token for an Infisical access-token response."""
    return _post_json(
        f"{settings.infisical_svc_url.rstrip('/')}{INFISICAL_AUTH_PATH}",
        {"identityId": settings.infisical_identity_id, "jwt": jwt},
    )


def get_access_token() -> str | None:
    """Return a cached Infisical access token, refreshing it when expired."""
    global _access_token_cache

    now = time.time()
    if _access_token_cache and _access_token_cache[1] > now:
        return _access_token_cache[0]

    jwt = mint_service_account_token()
    if not jwt:
        return None

    response = kubernetes_login(jwt)
    if not response:
        return None

    access_token = response.get("accessToken")
    if not access_token:
        return None

    try:
        expires_in = min(int(response.get("expiresIn", 86400)), 86400)
    except (TypeError, ValueError):
        expires_in = 86400

    _access_token_cache = (access_token, now + expires_in)
    return access_token


def list_folders(access_token: str) -> list[str]:
    """List folders in the configured Infisical project environment."""
    query = urllib.parse.urlencode(
        {
            "projectId": settings.infisical_project_id,
            "environment": settings.infisical_environment,
            "path": "/",
        }
    )
    response = _get_json(
        f"{settings.infisical_svc_url.rstrip('/')}{INFISICAL_FOLDERS_PATH}?{query}",
        token=access_token,
    )
    return [
        folder["name"]
        for folder in (response or {}).get("folders", [])
        if isinstance(folder, dict) and folder.get("name")
    ]


def list_secrets_at_path(access_token: str, path: str) -> list[dict]:
    """List raw Infisical secrets at one path."""
    query = urllib.parse.urlencode(
        {
            "workspaceId": settings.infisical_project_id,
            "environment": settings.infisical_environment,
            "secretPath": path,
        }
    )
    response = _get_json(
        f"{settings.infisical_svc_url.rstrip('/')}{INFISICAL_SECRETS_PATH}?{query}",
        token=access_token,
    )
    secrets = (response or {}).get("secrets", [])
    return secrets if isinstance(secrets, list) else []


def list_all_secrets() -> list[dict]:
    """List secrets from the root path and each discovered folder."""
    access_token = get_access_token()
    if not access_token:
        return []

    secrets = list_secrets_at_path(access_token, "/")
    for folder in list_folders(access_token):
        secrets.extend(list_secrets_at_path(access_token, f"/{folder}"))
    return secrets


def get_secret_value(secret_key: str) -> str | None:
    """Get the value of a specific secret by key.
    
    Args:
        secret_key: The secret key name
        
    Returns:
        The secret value if found, None otherwise
    """
    access_token = get_access_token()
    if not access_token:
        return None
    
    # Search in root path first
    secrets = list_secrets_at_path(access_token, "/")
    for secret in secrets:
        if secret.get("secretKey") == secret_key:
            return secret.get("secretValue")
    
    # Search in folders
    for folder in list_folders(access_token):
        secrets = list_secrets_at_path(access_token, f"/{folder}")
        for secret in secrets:
            if secret.get("secretKey") == secret_key:
                return secret.get("secretValue")
    
    return None


def list_secret_crds() -> list[dict]:
    """List InfisicalSecret custom resources across all namespaces."""
    headers = _build_headers()
    if not headers:
        logger.warning("No Kubernetes service account token available")
        return []

    response = _get_json(
        INFISICAL_SECRETS_CRD_URL,
        token=headers["Authorization"].removeprefix("Bearer "),
        context=_build_ssl_context(),
    )
    items = (response or {}).get("items", [])
    return items if isinstance(items, list) else []


def reset() -> None:
    """Clear the cached Infisical access token."""
    global _access_token_cache
    _access_token_cache = None
