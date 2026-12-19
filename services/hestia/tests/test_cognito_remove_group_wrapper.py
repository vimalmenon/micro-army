import asyncio
import logging
from unittest.mock import MagicMock, patch

import pytest
from auth import cognito
from botocore.exceptions import ClientError


def test_remove_user_from_group_wrapper_success_logs_info_and_uses_module_client(
    monkeypatch, caplog
):
    monkeypatch.setattr(cognito.settings, "cognito_user_pool_id", "pool-123")
    response = {"ResponseMetadata": {"HTTPStatusCode": 200}}
    client = MagicMock()
    client.admin_remove_user_from_group.return_value = response
    with (
        patch.object(cognito, "_admin_client", return_value=client) as factory,
        caplog.at_level(logging.INFO, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.remove_user_from_group("alice", "Admin"))
    assert result == response
    factory.assert_called_once_with()
    client.admin_remove_user_from_group.assert_called_once_with(
        UserPoolId="pool-123", Username="alice", GroupName="Admin"
    )
    assert any(
        "admin_remove_user_from_group" in m and "alice" in m and "Admin" in m
        for m in caplog.messages
    )
    assert cognito.remove_user_from_group.__doc__


@pytest.mark.parametrize(
    "code",
    ["ResourceNotFoundException", "InternalErrorException", "TooManyRequestsException"],
)
def test_remove_user_from_group_wrapper_catches_client_error_logs_and_fails_soft(
    monkeypatch, caplog, code
):
    monkeypatch.setattr(cognito.settings, "cognito_user_pool_id", "pool-123")
    client = MagicMock()
    client.admin_remove_user_from_group.side_effect = ClientError(
        {"Error": {"Code": code, "Message": "boom"}}, "AdminRemoveUserFromGroup"
    )
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.ERROR, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.remove_user_from_group("alice", "Admin"))
    assert result == {}
    assert any(
        "failed for alice group Admin" in m and code in m for m in caplog.messages
    )
