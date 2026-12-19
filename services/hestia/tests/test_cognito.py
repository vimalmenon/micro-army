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
