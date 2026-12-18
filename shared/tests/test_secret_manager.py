"""Tests for shared.secret_manager module."""

import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import botocore
import pytest
import secret_manager
from secret_manager import SecretsManager


@pytest.fixture(autouse=True)
def reset():
    SecretsManager.reset()
    yield
    SecretsManager.reset()


@pytest.fixture(autouse=True)
def mock_env():
    with patch.dict(
        os.environ,
        {
            "AWS_ACCESS_KEY_ID": "test-key",
            "AWS_SECRET_ACCESS_KEY": "test-secret",
            "AWS_REGION": "us-east-1",
        },
        clear=True,
    ):
        yield


@pytest.fixture
def mock_boto3():
    with patch("secret_manager.boto3") as mock_boto3:
        mock_client = MagicMock()
        mock_client.get_secret_value.return_value = {
            "SecretString": json.dumps({"username": "admin", "password": "secret123"}),
        }
        mock_boto3.client.return_value = mock_client
        yield {"boto3": mock_boto3, "client": mock_client}


class TestSecretsManagerInit:
    def test_creates_client_once(self, mock_boto3):
        SecretsManager._get_client()
        mock_boto3["boto3"].client.assert_called_once_with(
            "secretsmanager",
            aws_access_key_id="test-key",
            aws_secret_access_key="test-secret",
            region_name="us-east-1",
        )

    def test_reuses_cached_client(self, mock_boto3):
        c1 = SecretsManager._get_client()
        c2 = SecretsManager._get_client()
        assert c1 is c2
        mock_boto3["boto3"].client.assert_called_once()

    def test_initializes_lazily_on_get(self, mock_boto3):
        mock_boto3["boto3"].client.assert_not_called()
        SecretsManager.get_secret("test/secret")
        mock_boto3["boto3"].client.assert_called_once()


class TestGetSecret:
    def test_returns_parsed_json(self, mock_boto3):
        result = SecretsManager.get_secret("prod/db-creds")
        assert result == {"username": "admin", "password": "secret123"}

    def test_caches_result(self, mock_boto3):
        SecretsManager.get_secret("prod/db-creds")
        SecretsManager.get_secret("prod/db-creds")
        mock_boto3["client"].get_secret_value.assert_called_once()

    def test_separate_secrets_not_cached_together(self, mock_boto3):
        SecretsManager.get_secret("secret-a")
        SecretsManager.get_secret("secret-b")
        assert mock_boto3["client"].get_secret_value.call_count == 2

    def test_raises_on_missing_secret(self, mock_boto3):
        mock_boto3["client"].get_secret_value.side_effect = (
            botocore.exceptions.ClientError(
                {"Error": {"Code": "ResourceNotFoundException"}},
                "GetSecretValue",
            )
        )
        with pytest.raises(botocore.exceptions.ClientError):
            SecretsManager.get_secret("nonexistent/secret")

    def test_network_error(self, mock_boto3):
        mock_boto3["client"].get_secret_value.side_effect = (
            botocore.exceptions.BotoCoreError()
        )
        with pytest.raises(botocore.exceptions.BotoCoreError):
            SecretsManager.get_secret("network-error")


class TestEnvFallback:
    def test_defaults_region(self, mock_boto3):
        with patch.dict(os.environ, {"AWS_REGION": ""}, clear=True):
            kwargs = SecretsManager._build_client_kwargs()
            assert kwargs["region_name"] == "us-east-1"

    def test_handles_missing_keys(self, mock_boto3):
        with patch.dict(os.environ, {}, clear=True):
            kwargs = SecretsManager._build_client_kwargs()
            assert kwargs == {"region_name": "us-east-1"}


class TestCache:
    def test_clear_cache_forces_new_fetch(self, mock_boto3):
        SecretsManager.get_secret("test/secret")
        SecretsManager.clear_cache()
        SecretsManager.get_secret("test/secret")
        assert mock_boto3["client"].get_secret_value.call_count == 2

    def test_reset_clears_both_client_and_cache(self, mock_boto3):
        SecretsManager.get_secret("test/secret")
        SecretsManager.reset()
        SecretsManager.get_secret("test/secret")
        assert mock_boto3["boto3"].client.call_count == 2


def test_module_docstring_documents_elevenlabs_trial_key_storage():
    docstring = secret_manager.__doc__ or ""

    assert "ElevenLabs" in docstring
    assert "secrets.completeautomate.com" in docstring
    assert "secrets/infisical-operator" in docstring
    assert "ELEVENLABS_API_KEY" in docstring
    assert "1 December 2026" in docstring
    assert "comparison only" in docstring
    assert "not the final provider decision" in docstring
    assert "production default" in docstring


class TestAzureSpeechSecrets:
    def _set_secret(self, mock_boto3, payload):
        mock_boto3["client"].get_secret_value.return_value = {
            "SecretString": json.dumps(payload),
        }

    def test_reads_key_and_region_reusing_cached_client(self, mock_boto3):
        self._set_secret(
            mock_boto3,
            {"AZURE_SPEECH_KEY": "az-key-value", "AZURE_SPEECH_REGION": "eastus"},
        )

        first = SecretsManager.get_azure_speech_secrets()
        second = SecretsManager.get_azure_speech_config()

        assert first == {"key": "az-key-value", "region": "eastus"}
        assert second == first
        mock_boto3["boto3"].client.assert_called_once()
        mock_boto3["client"].get_secret_value.assert_called_once_with(
            SecretId="prod/azure-speech"
        )

    def test_accepts_lowercase_fields_and_strips_whitespace(self, mock_boto3):
        self._set_secret(
            mock_boto3,
            {"azure_speech_key": "  key  ", "azure_speech_region": " westeurope "},
        )

        assert SecretsManager.get_azure_speech_secrets() == {
            "key": "key",
            "region": "westeurope",
        }

    def test_clear_cache_keeps_same_cached_client(self, mock_boto3):
        self._set_secret(
            mock_boto3,
            {"AZURE_SPEECH_KEY": "az-key-value", "AZURE_SPEECH_REGION": "eastus"},
        )
        SecretsManager.get_azure_speech_secrets()
        SecretsManager.clear_cache()
        SecretsManager.get_azure_speech_secrets()

        mock_boto3["boto3"].client.assert_called_once()
        assert mock_boto3["client"].get_secret_value.call_count == 2

    def test_missing_secret_returns_none_without_logging_values(
        self, mock_boto3, caplog
    ):
        mock_boto3["client"].get_secret_value.side_effect = (
            botocore.exceptions.ClientError(
                {"Error": {"Code": "ResourceNotFoundException"}},
                "GetSecretValue",
            )
        )

        with caplog.at_level("ERROR", logger="secret_manager"):
            result = SecretsManager.get_azure_speech_secrets()

        assert result is None
        assert "prod/azure-speech" in caplog.text
        assert "ClientError" in caplog.text
        assert "az-key-value" not in caplog.text

    def test_missing_field_returns_none(self, mock_boto3, caplog):
        self._set_secret(mock_boto3, {"AZURE_SPEECH_REGION": "eastus"})

        with caplog.at_level("ERROR", logger="secret_manager"):
            result = SecretsManager.get_azure_speech_secrets()

        assert result is None
        assert "AZURE_SPEECH_KEY" in caplog.text
        assert "eastus" not in caplog.text

    def test_non_object_payload_returns_none(self, mock_boto3, caplog):
        self._set_secret(mock_boto3, ["not", "a", "dict"])

        with caplog.at_level("ERROR", logger="secret_manager"):
            result = SecretsManager.get_azure_speech_secrets()

        assert result is None
        assert "prod/azure-speech" in caplog.text


def test_secret_value_absent_from_list_and_get_responses():
    secret_value = "super-secret-plaintext-value"
    created_at = "2026-01-01T00:00:00+00:00"
    updated_at = "2026-01-02T00:00:00+00:00"
    secret_manager.clear_secret_metadata()

    try:
        with patch(
            "secret_manager._store_secret_metadata",
            new=AsyncMock(wraps=secret_manager._store_secret_metadata),
        ) as store:
            created = asyncio.run(
                secret_manager.create_secret(
                    "db-password",
                    secret_value,
                    version=3,
                    created_at=created_at,
                    updated_at=updated_at,
                )
            )
            listing = asyncio.run(secret_manager.list_secrets())
            got = asyncio.run(secret_manager.get_secret_metadata("db-password"))
    finally:
        secret_manager.clear_secret_metadata()

    list_json = json.dumps(listing)
    get_json = json.dumps(got)
    assert secret_value not in list_json
    assert secret_value not in get_json
    assert secret_value not in json.dumps(created)
    assert store.await_count == 1

    assert listing["count"] == 1
    list_item = listing["secrets"][0]
    for payload in (created, list_item, got):
        assert payload["name"] == "db-password"
        assert payload["created_at"] == created_at
        assert payload["updated_at"] == updated_at
        assert payload["version"] == 3


def _reset_secret_store_after(fn):
    secret_manager.clear_secret_metadata()
    try:
        return fn()
    finally:
        secret_manager.clear_secret_metadata()


def test_create_secret_handler_uses_asyncmock_and_asyncio_run():
    store = AsyncMock(wraps=secret_manager._store_secret_metadata)
    with patch("secret_manager._store_secret_metadata", new=store):
        created = _reset_secret_store_after(
            lambda: asyncio.run(
                secret_manager.create_secret(
                    "api-key",
                    "plaintext-api-key",
                    version=1,
                    created_at="2026-01-01T00:00:00+00:00",
                    updated_at="2026-01-01T00:00:00+00:00",
                )
            )
        )

    assert store.await_count == 1
    assert created["name"] == "api-key"
    assert created["version"] == 1
    assert "plaintext-api-key" not in json.dumps(created)


def test_rotate_secret_handler_uses_asyncmock_and_asyncio_run():
    secret_manager.clear_secret_metadata()
    try:
        asyncio.run(
            secret_manager.create_secret(
                "api-key",
                "plaintext-api-key",
                version=1,
                created_at="2026-01-01T00:00:00+00:00",
                updated_at="2026-01-01T00:00:00+00:00",
            )
        )
        store = AsyncMock(wraps=secret_manager._store_secret_metadata)
        with patch("secret_manager._store_secret_metadata", new=store):
            rotated = asyncio.run(
                secret_manager.rotate_secret(
                    "api-key",
                    "new-plaintext-value",
                    updated_at="2026-01-03T00:00:00+00:00",
                )
            )
        missing = asyncio.run(secret_manager.rotate_secret("does-not-exist"))
    finally:
        secret_manager.clear_secret_metadata()

    assert store.await_count == 1
    assert rotated is not None
    assert rotated["version"] == 2
    assert rotated["updated_at"] == "2026-01-03T00:00:00+00:00"
    assert "new-plaintext-value" not in json.dumps(rotated)
    assert missing is None


def test_delete_secret_handler_uses_asyncmock_and_asyncio_run():
    secret_manager.clear_secret_metadata()
    try:
        asyncio.run(secret_manager.create_secret("api-key", "plaintext-api-key"))
        delete_helper = AsyncMock(wraps=secret_manager._delete_secret_metadata)
        with patch("secret_manager._delete_secret_metadata", new=delete_helper):
            deleted = asyncio.run(secret_manager.delete_secret("api-key"))
        remaining = asyncio.run(secret_manager.list_secrets())
        missing = asyncio.run(secret_manager.delete_secret("api-key"))
    finally:
        secret_manager.clear_secret_metadata()

    assert delete_helper.await_count == 1
    assert deleted is True
    assert remaining == {"secrets": [], "count": 0}
    assert missing is False
