import asyncio
import logging
from unittest.mock import MagicMock, patch

import pytest
from auth import cognito
from botocore.exceptions import ClientError


def test_add_user_to_group_wrapper_success_logs_info_and_uses_module_client(
    monkeypatch, caplog
):
    monkeypatch.setattr(cognito.settings, "cognito_user_pool_id", "pool-123")
    response = {"ResponseMetadata": {"HTTPStatusCode": 200}}
    client = MagicMock()
    client.admin_add_user_to_group.return_value = response
    with (
        patch.object(cognito, "_admin_client", return_value=client) as factory,
        caplog.at_level(logging.INFO, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.add_user_to_group("alice", "Admin"))
    assert result == response
    factory.assert_called_once_with()
    client.admin_add_user_to_group.assert_called_once_with(
        UserPoolId="pool-123", Username="alice", GroupName="Admin"
    )
    assert any(
        "admin_add_user_to_group" in m and "alice" in m and "Admin" in m
        for m in caplog.messages
    )
    assert cognito.add_user_to_group.__doc__


@pytest.mark.parametrize(
    "code",
    ["ResourceNotFoundException", "InternalErrorException", "TooManyRequestsException"],
)
def test_add_user_to_group_wrapper_catches_client_error_logs_and_fails_soft(
    monkeypatch, caplog, code
):
    monkeypatch.setattr(cognito.settings, "cognito_user_pool_id", "pool-123")
    client = MagicMock()
    client.admin_add_user_to_group.side_effect = ClientError(
        {"Error": {"Code": code, "Message": "boom"}}, "AdminAddUserToGroup"
    )
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.ERROR, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.add_user_to_group("alice", "Admin"))
    assert result == {}
    assert any(
        "failed for alice group Admin" in m and code in m for m in caplog.messages
    )
