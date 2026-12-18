"""Shared helpers for reading platform secrets.

ElevenLabs Starter trial key (comparison only)
-----------------------------------------------
The $1 ElevenLabs Starter month was purchased before 1 December 2026 solely
to enable the side-by-side text-to-speech comparison against Azure Speech.
It is a trial purchase for comparison only, not the final provider decision,
and it must not switch or become the production default TTS provider.

The ElevenLabs API key is stored in Infisical at
https://secrets.completeautomate.com in namespace ``secrets/infisical-operator``
under the secret name ``ELEVENLABS_API_KEY``. The $1 Starter month expires
1 December 2026; after that date the key stops working unless a paid plan is
explicitly chosen as part of the final provider decision.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

# Azure Speech secrets live in Infisical (envSlug=prod) at the confirmed
# secretsPath ``/`` used by the cluster InfisicalSecret manifests. The narration
# job reads AZURE_SPEECH_KEY and AZURE_SPEECH_REGION from that path's secret
# payload (mirrored into AWS Secrets Manager as JSON under this secret id).
AZURE_SPEECH_INFISICAL_PATH = "/"
AZURE_SPEECH_INFISICAL_ENV = "prod"
AZURE_SPEECH_SECRET_ID = "prod/azure-speech"
AZURE_SPEECH_KEY_FIELD = "AZURE_SPEECH_KEY"
AZURE_SPEECH_REGION_FIELD = "AZURE_SPEECH_REGION"
_LOWER_AZURE_SPEECH_KEY_FIELD = "azure_speech_key"
_LOWER_AZURE_SPEECH_REGION_FIELD = "azure_speech_region"


class SecretsManager:
    """Fetch secrets from AWS Secrets Manager with in-memory caching.

    Each service still needs base AWS credentials (env vars or IAM role)
    to authenticate with Secrets Manager. Use this to fetch additional
    secrets at startup instead of baking them into config files or
    Kubernetes Secrets.

    Credentials are read from environment variables (AWS_ACCESS_KEY_ID,
    AWS_SECRET_ACCESS_KEY, AWS_REGION) — the same ones injected from
    the aws-dynamo-creds k8s secret.
    """

    _client: Any = None

    @classmethod
    def _build_client_kwargs(cls) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if key := os.environ.get("AWS_ACCESS_KEY_ID"):
            kwargs["aws_access_key_id"] = key
        if secret := os.environ.get("AWS_SECRET_ACCESS_KEY"):
            kwargs["aws_secret_access_key"] = secret
        if region := os.environ.get("AWS_REGION") or "us-east-1":
            kwargs["region_name"] = region
        return kwargs

    @classmethod
    def _get_client(cls):
        if cls._client is None:
            kwargs = cls._build_client_kwargs()
            cls._client = boto3.client("secretsmanager", **kwargs)
            logger.info(
                "AWS Secrets Manager client initialized (region=%s)",
                kwargs.get("region_name", "unknown"),
            )
        return cls._client

    @classmethod
    @lru_cache(maxsize=32)
    def get_secret(cls, secret_id: str) -> dict[str, Any]:
        """Fetch a secret from AWS Secrets Manager.

        Args:
            secret_id: The name or ARN of the secret (e.g. 'prod/db-password')

        Returns:
            Parsed JSON dict of the secret value.

        Raises:
            ClientError: If the secret doesn't exist or access is denied.
        """
        client = cls._get_client()
        try:
            resp = client.get_secret_value(SecretId=secret_id)
            secret_string = resp.get("SecretString", "{}")
            return json.loads(secret_string)
        except (ClientError, BotoCoreError) as e:
            logger.error("Failed to fetch secret '%s': %s", secret_id, e)
            raise

    @classmethod
    def get_azure_speech_secrets(cls) -> dict[str, str] | None:
        """Read the Azure Speech key and region via the cached boto3 client.

        Reads the secret at the confirmed Infisical path ``/`` (envSlug
        ``prod``) using :data:`AZURE_SPEECH_SECRET_ID` and accepts both
        ``AZURE_SPEECH_KEY`` / ``AZURE_SPEECH_REGION`` and their snake_case
        equivalents. Returns ``{"key": ..., "region": ...}`` on success.

        Fail-soft: returns ``None`` and logs an error (never the secret
        values, only the secret id/field names/error type) when the secret
        is missing, unreadable, malformed, or lacks either field.
        """
        try:
            data = cls.get_secret(AZURE_SPEECH_SECRET_ID)
        except (ClientError, BotoCoreError, ValueError, TypeError) as exc:
            logger.error(
                "Failed to read Azure Speech secret '%s': %s",
                AZURE_SPEECH_SECRET_ID,
                type(exc).__name__,
            )
            return None
        if not isinstance(data, dict):
            logger.error(
                "Azure Speech secret '%s' is not a JSON object",
                AZURE_SPEECH_SECRET_ID,
            )
            return None
        key = data.get(AZURE_SPEECH_KEY_FIELD) or data.get(
            _LOWER_AZURE_SPEECH_KEY_FIELD
        )
        region = data.get(AZURE_SPEECH_REGION_FIELD) or data.get(
            _LOWER_AZURE_SPEECH_REGION_FIELD
        )
        if not isinstance(key, str) or not key.strip():
            logger.error(
                "Azure Speech secret '%s' is missing %s",
                AZURE_SPEECH_SECRET_ID,
                AZURE_SPEECH_KEY_FIELD,
            )
            return None
        if not isinstance(region, str) or not region.strip():
            logger.error(
                "Azure Speech secret '%s' is missing %s",
                AZURE_SPEECH_SECRET_ID,
                AZURE_SPEECH_REGION_FIELD,
            )
            return None
        return {"key": key.strip(), "region": region.strip()}

    @classmethod
    def get_azure_speech_config(cls) -> dict[str, str] | None:
        """Alias for :meth:`get_azure_speech_secrets`."""
        return cls.get_azure_speech_secrets()

    @classmethod
    def clear_cache(cls):
        """Clear the LRU cache (useful during testing)."""
        cls.get_secret.cache_clear()

    @classmethod
    def reset(cls):
        """Reset the client (useful during testing)."""
        cls._client = None
        cls.clear_cache()


# ── Metadata-only secret handlers ──────────────────────────────────────────
_SECRET_METADATA: dict[str, dict[str, Any]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _store_secret_metadata(metadata: dict[str, Any]) -> None:
    """Persist secret metadata (never the plaintext value)."""
    _SECRET_METADATA[metadata["name"]] = dict(metadata)


async def _delete_secret_metadata(name: str) -> None:
    """Delete stored secret metadata by name."""
    _SECRET_METADATA.pop(name, None)


async def create_secret(
    name: str,
    value: str,
    *,
    version: int = 1,
    created_at: str | None = None,
    updated_at: str | None = None,
) -> dict[str, Any]:
    """Create a secret and return metadata only (never the plaintext value).

    The plaintext ``value`` is accepted for the create operation but is never
    stored or returned; callers only receive ``name``, ``version``, and ISO
    ``created_at``/``updated_at`` timestamps.
    """
    now = _now_iso()
    metadata: dict[str, Any] = {
        "name": name,
        "version": version,
        "created_at": created_at or now,
        "updated_at": updated_at or now,
    }
    await _store_secret_metadata(metadata)
    logger.info("secret created: %s", name)
    return dict(metadata)


async def rotate_secret(
    name: str,
    value: str | None = None,
    *,
    updated_at: str | None = None,
) -> dict[str, Any] | None:
    """Rotate a secret, incrementing its version and returning metadata only."""
    metadata = _SECRET_METADATA.get(name)
    if metadata is None:
        return None
    rotated = {
        **metadata,
        "version": int(metadata.get("version", 0)) + 1,
        "updated_at": updated_at or _now_iso(),
    }
    await _store_secret_metadata(rotated)
    logger.info("secret rotated: %s", name)
    return dict(rotated)


async def delete_secret(name: str) -> bool:
    """Delete a secret by name, returning whether it existed."""
    if name not in _SECRET_METADATA:
        return False
    await _delete_secret_metadata(name)
    logger.info("secret deleted: %s", name)
    return True


async def list_secrets() -> dict[str, Any]:
    """List secret metadata entries as ``{secrets: [...], count}``."""
    secrets = [dict(item) for item in _SECRET_METADATA.values()]
    return {"secrets": secrets, "count": len(secrets)}


async def get_secret_metadata(name: str) -> dict[str, Any] | None:
    """Return metadata for one secret by name (never the plaintext value)."""
    metadata = _SECRET_METADATA.get(name)
    return dict(metadata) if metadata is not None else None


def clear_secret_metadata() -> None:
    """Clear the in-memory secret metadata registry (for tests)."""
    _SECRET_METADATA.clear()
