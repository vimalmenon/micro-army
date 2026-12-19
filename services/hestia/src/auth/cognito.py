"""AWS Cognito JWT verification — JWKS fetching + token validation."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from logging import getLogger
from typing import Any, cast

import httpx

try:
    import boto3
except ModuleNotFoundError:  # pragma: no cover - covered via patched client tests
    boto3 = None

try:
    from botocore.exceptions import ClientError
except ModuleNotFoundError:  # pragma: no cover - covered via patched client tests

    class ClientError(Exception):
        """Fallback ClientError when botocore is unavailable."""


try:
    from jose import jwk, jws
    from jose.constants import Algorithms
    from jose.exceptions import JWSError, JWTError

    JOSE_EXCEPTIONS: tuple[type[BaseException], ...] = (JWTError, JWSError)
    _JOSE_IMPORT_ERROR: ModuleNotFoundError | None = None
except ModuleNotFoundError as exc:  # pragma: no cover - only when python-jose missing
    jwk = cast(Any, None)
    jws = cast(Any, None)
    Algorithms = cast(Any, None)

    JOSE_EXCEPTIONS = (Exception,)
    _JOSE_IMPORT_ERROR = exc

from config import settings

logger = getLogger(__name__)

# Existing admin-client pattern (COM-1606 confirmation, no functional change):
# - Sync boto3 client is built per call by module-level `_admin_client()` using
#   `boto3.client("cognito-idp", region_name=settings.cognito_region)`; there is
#   no cached module-level client object.
# - The user pool id is read from `settings.cognito_user_pool_id` via `_pool_id()`.
# - Admin wrappers are async defs that call the sync boto3 method in a worker
#   thread via `asyncio.to_thread` (through `_call_admin` or directly).
# - Logging uses module logger `logging.getLogger(__name__)` with logger.info on
#   mutating calls and logger.error on upstream failures.

JWKS_CACHE_TTL_SECONDS = 3600  # 1 hour
MAX_TOKEN_AGE_SECONDS = 3600  # 1 hour


@dataclass
class CognitoClaims:
    """Standard Cognito ID / access token claims."""

    sub: str
    email: str | None = None
    email_verified: bool | None = None
    username: str | None = None
    cognito_groups: list[str] = field(default_factory=list)
    token_use: str = ""
    exp: int = 0
    iat: int = 0
    iss: str = ""
    client_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_expired(self) -> bool:
        return time.time() > self.exp


class CognitoJWTVerifier:
    """Verifies JWT tokens issued by AWS Cognito user pools.

    Fetches and caches JWKS from the pool's well-known JWKS URL.
    """

    def __init__(self) -> None:
        self._jwks_cache: dict[str, Any] | None = None
        self._jwks_cached_at: float = 0.0

    @property
    def _jwks_url(self) -> str:
        region = settings.cognito_region
        pool_id = settings.cognito_user_pool_id
        return (
            f"https://cognito-idp.{region}.amazonaws.com/"
            f"{pool_id}/.well-known/jwks.json"
        )

    async def _fetch_jwks(self) -> dict[str, Any]:
        """Fetch JWKS from Cognito, with simple TTL caching."""
        now = time.time()
        if (
            self._jwks_cache is not None
            and now - self._jwks_cached_at < JWKS_CACHE_TTL_SECONDS
        ):
            return self._jwks_cache

        # When Cognito is not configured, return empty to avoid spamming errors
        if not settings.cognito_user_pool_id or not settings.cognito_app_client_id:
            return {"keys": []}

        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(self._jwks_url, timeout=10)
                resp.raise_for_status()
                self._jwks_cache = cast(dict[str, Any], resp.json())
                self._jwks_cached_at = now
                return self._jwks_cache
        except (httpx.RequestError, json.JSONDecodeError) as exc:
            logger.warning("Failed to fetch Cognito JWKS: %s", exc)
            return self._jwks_cache or {"keys": []}

    async def _get_public_key(self, kid: str) -> dict[str, Any] | None:
        """Look up the JWK whose ``kid`` matches the token header."""
        jwks = await self._fetch_jwks()
        for key in cast(list[dict[str, Any]], jwks.get("keys", [])):
            if key.get("kid") == kid:
                return key
        return None

    async def verify(self, token: str) -> CognitoClaims:  # noqa: C901
        """Verify a Cognito JWT and return parsed claims.

        Raises ``ValueError`` (with a human-readable message) on any
        validation failure.
        """
        if _JOSE_IMPORT_ERROR is not None:
            raise ValueError(
                "python-jose is required for Cognito JWT verification"
            ) from _JOSE_IMPORT_ERROR

        if not token:
            raise ValueError("No token provided")

        # ---- 1. Decode header without verification to get the kid ----
        try:
            header = jws.get_unverified_header(token)
        except JOSE_EXCEPTIONS as exc:
            raise ValueError(f"Invalid token header: {exc}") from exc

        kid = header.get("kid")
        if not kid:
            raise ValueError("Token header missing 'kid'")

        # ---- 2. Look up the matching public key ----
        public_key = await self._get_public_key(kid)
        if public_key is None:
            raise ValueError(
                f"No matching public key found for kid '{kid}'. "
                "Verify COGNITO_USER_POOL_ID is correct."
            )

        key = jwk.construct(public_key, algorithm=Algorithms.RS256)

        # ---- 3. Verify signature & decode payload ----
        try:
            payload_raw = jws.verify(token, key, algorithms=[Algorithms.RS256])
            payload: dict[str, Any] = json.loads(payload_raw.decode("utf-8"))
        except JOSE_EXCEPTIONS as exc:
            raise ValueError(f"Token signature verification failed: {exc}") from exc

        # ---- 4. Validate standard claims ----
        token_use = payload.get("token_use", "")
        if token_use not in ("id", "access"):
            raise ValueError(
                f"Unexpected token_use '{token_use}'. Expected 'id' or 'access'."
            )

        # Expiration
        exp = payload.get("exp", 0)
        if time.time() > exp:
            raise ValueError("Token has expired")

        # Issued-at (replay protection)
        iat = payload.get("iat", 0)
        if iat and time.time() - iat > MAX_TOKEN_AGE_SECONDS:
            raise ValueError(
                f"Token issued at {iat} is too old "
                f"(max age {MAX_TOKEN_AGE_SECONDS}s)"
            )

        # Audience / client_id
        expected_client_id = settings.cognito_app_client_id
        aud = payload.get("aud") or payload.get("client_id")
        if aud and aud != expected_client_id:
            raise ValueError(
                f"Token audience '{aud}' does not match configured "
                "COGNITO_APP_CLIENT_ID"
            )

        # Issuer
        expected_iss = (
            f"https://cognito-idp.{settings.cognito_region}.amazonaws.com/"
            f"{settings.cognito_user_pool_id}"
        )
        iss = payload.get("iss", "")
        if iss and iss != expected_iss:
            raise ValueError(
                f"Token issuer '{iss}' does not match expected Cognito pool"
            )

        # ---- 5. Build claims object ----
        cognito_groups: list[str] = payload.get("cognito:groups", [])
        return CognitoClaims(
            sub=payload.get("sub", ""),
            email=payload.get("email"),
            email_verified=payload.get("email_verified"),
            username=payload.get("cognito:username") or payload.get("username"),
            cognito_groups=cognito_groups,
            token_use=token_use,
            exp=exp,
            iat=iat,
            iss=iss,
            client_id=aud,
            raw=payload,
        )


# Singleton — reused across requests
verifier = CognitoJWTVerifier()


def _admin_client():
    """Build a sync boto3 cognito-idp client from settings.cognito_region on each call."""
    if boto3 is None:
        raise RuntimeError("boto3 is required for Cognito admin operations")
    return boto3.client("cognito-idp", region_name=settings.cognito_region)


def _pool_id() -> str:
    """Read settings.cognito_user_pool_id synchronously, raising if unset."""
    if not settings.cognito_user_pool_id:
        raise RuntimeError("cognito_user_pool_id is not configured")
    return settings.cognito_user_pool_id


async def _call_admin(method_name: str, **kwargs):
    """Run the blocking boto3 admin call in a worker thread via asyncio.to_thread."""
    client = _admin_client()
    method = getattr(client, method_name)
    return await asyncio.to_thread(method, **kwargs)


async def list_users(limit: int = 60, next_token: str | None = None) -> list[dict]:
    """List all Cognito users, paginating with NextToken/PaginationToken.

    Reuses the module-level ``_admin_client`` factory (via ``_call_admin``) and
    the ``cognito_user_pool_id`` setting. Page size is bounded to 1..60;
    follows PaginationToken/NextToken until exhausted and returns the collected
    user objects. Upstream errors are logged and fail soft with collected users.
    """
    page_size = max(1, min(int(limit), 60))
    pool_id = _pool_id()
    users: list[dict] = []
    token = next_token
    while True:
        params: dict[str, str | int] = {"UserPoolId": pool_id, "Limit": page_size}
        if token:
            params["PaginationToken"] = token
        try:
            resp = await _call_admin("list_users", **params)
        except Exception as exc:
            logger.error("Cognito list_users failed: %s", exc)
            break
        if isinstance(resp, dict):
            page_users = resp.get("Users") or []
            if isinstance(page_users, list):
                users.extend(user for user in page_users if isinstance(user, dict))
            token = resp.get("PaginationToken") or resp.get("NextToken") or None
        else:
            token = None
        if not token:
            break
    return users


async def create_user(
    email: str, temporary_password: str | None = None, message_action: str = "SUPPRESS"
) -> dict[str, Any]:
    """Create a Cognito user via AdminCreateUser, logging and failing soft.

    Reuses the existing module-level ``_admin_client`` client and
    ``cognito_user_pool_id`` setting. Logs info for the mutating call and its
    success, catches botocore ``ClientError``, logs an error, and returns an
    empty dict instead of raising to the caller.
    """
    params: dict[str, Any] = {
        "UserPoolId": _pool_id(),
        "Username": email,
        "UserAttributes": [{"Name": "email", "Value": email}],
        "MessageAction": message_action,
    }
    if temporary_password:
        params["TemporaryPassword"] = temporary_password
    logger.info(
        "Cognito admin_create_user called: username=%s pool_id=%s",
        email,
        params["UserPoolId"],
    )
    try:
        result = await _call_admin("admin_create_user", **params)
    except ClientError as exc:
        logger.error("Cognito admin_create_user failed for %s: %s", email, exc)
        return {}
    logger.info("Cognito admin_create_user succeeded for %s", email)
    return result


async def list_cognito_users(
    limit: int = 60,
    next_token: str | None = None,
    pagination_token: str | None = None,
) -> list[dict]:
    """Module-level async helper wrapping Cognito ListUsers with pagination token pass-through."""
    token = next_token or pagination_token
    return await list_users(limit=limit, next_token=token)


async def admin_create_user(
    email: str, temporary_password: str | None = None, message_action: str = "SUPPRESS"
) -> dict[str, Any]:
    """Module-level async helper wrapping Cognito AdminCreateUser."""
    return await create_user(
        email=email,
        temporary_password=temporary_password,
        message_action=message_action,
    )


async def delete_user(username: str) -> dict:
    """Delete a Cognito user via admin_delete_user, logging and failing soft.

    Reuses the module-level ``_admin_client`` client and the
    ``cognito_user_pool_id`` setting. Logs an info line for the mutating call;
    catches botocore ``ClientError``, logs an error, and returns an empty dict
    instead of raising to the caller.
    """
    client = _admin_client()
    pool_id = _pool_id()
    logger.info(
        "Cognito admin_delete_user called: username=%s pool_id=%s",
        username,
        pool_id,
    )
    try:
        return await asyncio.to_thread(
            client.admin_delete_user, UserPoolId=pool_id, Username=username
        )
    except ClientError as exc:
        logger.error("Cognito admin_delete_user failed for %s: %s", username, exc)
        return {}


async def list_groups(
    limit: int = 60,
    next_token: str | None = None,
) -> list[dict[str, Any]]:
    """List all Cognito groups, paginating with NextToken and a bounded page size.

    Reuses the existing module-level Cognito admin client factory and
    cognito_user_pool_id setting. Page size is clamped to the bounded range
    1..60 (AWS ListGroups maximum); follows NextToken until exhausted and
    returns the collected group objects.
    """
    page_size = max(1, min(int(limit), 60))
    pool_id = _pool_id()
    client = _admin_client()
    groups: list[dict[str, Any]] = []
    token = next_token
    while True:
        params: dict[str, Any] = {"UserPoolId": pool_id, "Limit": page_size}
        if token:
            params["NextToken"] = token
        response = await asyncio.to_thread(client.list_groups, **params)
        if isinstance(response, dict):
            page_groups = response.get("Groups") or []
            if isinstance(page_groups, list):
                groups.extend(group for group in page_groups if isinstance(group, dict))
            token = response.get("NextToken") or None
        else:
            token = None
        if not token:
            break
    return groups


async def add_user_to_group(username: str, group_name: str) -> dict:
    """Add a Cognito user to a group, logging and failing soft on errors.

    Reuses the module-level ``_admin_client`` client and the
    ``cognito_user_pool_id`` setting. Logs an info line for the mutating call;
    catches botocore ``ClientError``, logs an error, and returns an empty dict
    instead of raising to the caller.
    """
    client = _admin_client()
    pool_id = _pool_id()
    logger.info(
        "Cognito admin_add_user_to_group called: username=%s group=%s pool_id=%s",
        username,
        group_name,
        pool_id,
    )
    try:
        return await asyncio.to_thread(
            client.admin_add_user_to_group,
            UserPoolId=pool_id,
            Username=username,
            GroupName=group_name,
        )
    except ClientError as exc:
        logger.error(
            "Cognito admin_add_user_to_group failed for %s group %s: %s",
            username,
            group_name,
            exc,
        )
        return {}


async def remove_user_from_group(username: str, group_name: str) -> dict:
    """Remove a Cognito user from a group, logging and failing soft on errors.

    Reuses the module-level ``_admin_client`` client and the
    ``cognito_user_pool_id`` setting. Logs an info line for the mutating call;
    catches botocore ``ClientError``, logs an error, and returns an empty dict
    instead of raising to the caller.
    """
    client = _admin_client()
    pool_id = _pool_id()
    logger.info(
        "Cognito admin_remove_user_from_group called: username=%s group=%s pool_id=%s",
        username,
        group_name,
        pool_id,
    )
    try:
        return await asyncio.to_thread(
            client.admin_remove_user_from_group,
            UserPoolId=pool_id,
            Username=username,
            GroupName=group_name,
        )
    except ClientError as exc:
        logger.error(
            "Cognito admin_remove_user_from_group failed for %s group %s: %s",
            username,
            group_name,
            exc,
        )
        return {}
