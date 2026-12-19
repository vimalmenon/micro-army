import asyncio
import logging
from unittest.mock import MagicMock, patch

import pytest
from auth import cognito
from botocore.exceptions import ClientError


def test_delete_user_wrapper_success_logs_info_and_uses_module_client(
    monkeypatch, caplog
):
    monkeypatch.setattr(cognito.settings, "cognito_user_pool_id", "pool-123")
    response = {"ResponseMetadata": {"HTTPStatusCode": 200}}
    client = MagicMock()
    client.admin_delete_user.return_value = response
    with (
        patch.object(cognito, "_admin_client", return_value=client) as factory,
        caplog.at_level(logging.INFO, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.delete_user("alice"))
    assert result == response
    factory.assert_called_once_with()
    client.admin_delete_user.assert_called_once_with(
        UserPoolId="pool-123", Username="alice"
    )
    assert any("admin_delete_user" in m and "alice" in m for m in caplog.messages)
    assert cognito.delete_user.__doc__


@pytest.mark.parametrize(
    "code",
    ["InternalErrorException", "TooManyRequestsException", "UserNotFoundException"],
)
def test_delete_user_wrapper_catches_client_error_logs_and_fails_soft(
    monkeypatch, caplog, code
):
    monkeypatch.setattr(cognito.settings, "cognito_user_pool_id", "pool-123")
    client = MagicMock()
    client.admin_delete_user.side_effect = ClientError(
        {"Error": {"Code": code, "Message": "boom"}}, "AdminDeleteUser"
    )
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.ERROR, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.delete_user("alice"))
    assert result == {}
    assert any("failed for alice" in m and code in m for m in caplog.messages)
