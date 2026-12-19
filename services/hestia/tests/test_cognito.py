import asyncio
import logging
from unittest.mock import MagicMock, patch

import pytest
from auth import cognito
from botocore.exceptions import ClientError


def test_list_users_paginates_next_token_with_mocked_boto3_client(
    _cognito_configured,
):
    client = MagicMock()
    client.list_users.side_effect = [
        {"Users": [{"Username": "alice"}], "PaginationToken": "tok-2"},
        {"Users": [{"Username": "bob"}], "PaginationToken": "tok-3"},
        {"Users": [{"Username": "carol"}]},
    ]
    with patch.object(cognito, "_admin_client", return_value=client) as factory:
        result = asyncio.run(cognito.list_users(limit=25))

    assert [u["Username"] for u in result] == ["alice", "bob", "carol"]
    assert factory.call_count == 3
    calls = client.list_users.call_args_list
    assert len(calls) == 3
    assert calls[0].kwargs == {"UserPoolId": "us-east-1_TESTPOOL", "Limit": 25}
    assert calls[1].kwargs == {
        "UserPoolId": "us-east-1_TESTPOOL",
        "Limit": 25,
        "PaginationToken": "tok-2",
    }
    assert calls[2].kwargs == {
        "UserPoolId": "us-east-1_TESTPOOL",
        "Limit": 25,
        "PaginationToken": "tok-3",
    }


def test_list_users_client_error_fails_soft_and_logs(_cognito_configured, caplog):
    client = MagicMock()
    client.list_users.side_effect = ClientError(
        {"Error": {"Code": "InternalErrorException", "Message": "boom"}},
        "ListUsers",
    )
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.ERROR, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.list_users())

    assert result == []
    assert any("Cognito list_users failed" in message for message in caplog.messages)


def test_list_groups_paginates_next_token_with_mocked_boto3_client(
    _cognito_configured,
):
    client = MagicMock()
    client.list_groups.side_effect = [
        {"Groups": [{"GroupName": "Admin"}], "NextToken": "g-2"},
        {"Groups": [{"GroupName": "operators"}]},
    ]
    with patch.object(cognito, "_admin_client", return_value=client) as factory:
        result = asyncio.run(cognito.list_groups(limit=10, next_token="g-1"))

    assert [g["GroupName"] for g in result] == ["Admin", "operators"]
    factory.assert_called_once_with()
    calls = client.list_groups.call_args_list
    assert calls[0].kwargs == {
        "UserPoolId": "us-east-1_TESTPOOL",
        "Limit": 10,
        "NextToken": "g-1",
    }
    assert calls[1].kwargs == {
        "UserPoolId": "us-east-1_TESTPOOL",
        "Limit": 10,
        "NextToken": "g-2",
    }


def test_list_groups_client_error_propagates(_cognito_configured):
    client = MagicMock()
    client.list_groups.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "denied"}},
        "ListGroups",
    )
    with patch.object(cognito, "_admin_client", return_value=client):
        with pytest.raises(ClientError):
            asyncio.run(cognito.list_groups())


def test_create_user_success_logs_info_with_mocked_boto3_client(
    _cognito_configured, caplog
):
    client = MagicMock()
    response = {"User": {"Username": "new@example.com"}}
    client.admin_create_user.return_value = response
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.INFO, logger="auth.cognito"),
    ):
        result = asyncio.run(
            cognito.create_user("new@example.com", "Temp-123!", "SUPPRESS")
        )
    assert result == response
    client.admin_create_user.assert_called_once_with(
        UserPoolId="us-east-1_TESTPOOL",
        Username="new@example.com",
        UserAttributes=[{"Name": "email", "Value": "new@example.com"}],
        MessageAction="SUPPRESS",
        TemporaryPassword="Temp-123!",
    )
    assert any(
        "admin_create_user" in m and "new@example.com" in m for m in caplog.messages
    )
    assert any(
        record.levelname == "INFO" and "succeeded" in record.getMessage()
        for record in caplog.records
    )


def test_create_user_client_error_logs_error_and_raises(_cognito_configured, caplog):
    client = MagicMock()
    client.admin_create_user.side_effect = ClientError(
        {"Error": {"Code": "UsernameExistsException", "Message": "exists"}},
        "AdminCreateUser",
    )
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.ERROR, logger="auth.cognito"),
    ):
        with pytest.raises(ClientError):
            asyncio.run(cognito.create_user("dup@example.com"))
    assert any(
        record.levelname == "ERROR"
        and "admin_create_user failed for dup@example.com" in record.getMessage()
        for record in caplog.records
    )


def test_delete_user_success_logs_info_with_mocked_boto3_client(
    _cognito_configured, caplog
):
    client = MagicMock()
    client.admin_delete_user.return_value = {
        "ResponseMetadata": {"HTTPStatusCode": 200}
    }
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.INFO, logger="auth.cognito"),
    ):
        asyncio.run(cognito.delete_user("alice"))
    assert any(
        record.levelname == "INFO"
        and "admin_delete_user" in record.getMessage()
        and "alice" in record.getMessage()
        for record in caplog.records
    )


def test_delete_user_client_error_logs_error_and_fails_soft(
    _cognito_configured, caplog
):
    client = MagicMock()
    client.admin_delete_user.side_effect = ClientError(
        {"Error": {"Code": "UserNotFoundException", "Message": "missing"}},
        "AdminDeleteUser",
    )
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.ERROR, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.delete_user("ghost"))
    assert result == {}
    assert any(
        record.levelname == "ERROR"
        and "admin_delete_user failed for ghost" in record.getMessage()
        for record in caplog.records
    )


def test_list_users_clamps_limit_and_follows_next_token_key(_cognito_configured):
    client = MagicMock()
    client.list_users.side_effect = [
        {"Users": [{"Username": "alice"}], "NextToken": "next-2"},
        {"Users": [{"Username": "bob"}]},
    ]
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(cognito.list_users(limit=500))
    assert [u["Username"] for u in result] == ["alice", "bob"]
    calls = client.list_users.call_args_list
    assert calls[0].kwargs == {"UserPoolId": "us-east-1_TESTPOOL", "Limit": 60}
    assert calls[1].kwargs == {
        "UserPoolId": "us-east-1_TESTPOOL",
        "Limit": 60,
        "PaginationToken": "next-2",
    }
