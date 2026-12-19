import asyncio
import inspect
from unittest.mock import MagicMock, call, patch

import pytest
from auth import cognito
from auth.cognito import admin_create_user, list_cognito_users


@pytest.mark.parametrize("helper", [list_cognito_users, admin_create_user])
def test_helpers_are_documented_coroutines(helper):
    assert inspect.iscoroutinefunction(helper)
    assert inspect.getdoc(helper)
    assert helper.__annotations__.get("return")


def test_list_cognito_users_passes_pagination_token(_cognito_configured):
    client = MagicMock()
    sdk_method = client.list_users
    sdk_method.return_value = {"Users": [{"Username": "a@b.com"}]}
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(cognito.list_cognito_users(limit=10, next_token="tok"))

    assert result == [{"Username": "a@b.com"}]
    sdk_method.assert_called_once_with(
        UserPoolId="us-east-1_TESTPOOL", Limit=10, PaginationToken="tok"
    )


def test_list_cognito_users_pagination_token_alias(_cognito_configured):
    client = MagicMock()
    sdk_method = client.list_users
    sdk_method.return_value = {"Users": [{"Username": "a@b.com"}]}
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(
            cognito.list_cognito_users(limit=10, pagination_token="tok2")
        )

    assert result == [{"Username": "a@b.com"}]
    sdk_method.assert_called_once_with(
        UserPoolId="us-east-1_TESTPOOL", Limit=10, PaginationToken="tok2"
    )


def test_list_cognito_users_without_token(_cognito_configured):
    client = MagicMock()
    sdk_method = client.list_users
    sdk_method.return_value = {"Users": [{"Username": "a@b.com"}]}
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(cognito.list_cognito_users())

    assert result == [{"Username": "a@b.com"}]
    sdk_method.assert_called_once_with(UserPoolId="us-east-1_TESTPOOL", Limit=60)


def test_list_users_collects_all_pages(_cognito_configured):
    client = MagicMock()
    sdk_method = client.list_users
    sdk_method.side_effect = [
        {"Users": [{"Username": "u1"}], "PaginationToken": "tok2"},
        {"Users": [{"Username": "u2"}]},
    ]
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(cognito.list_users())

    assert result == [{"Username": "u1"}, {"Username": "u2"}]
    assert sdk_method.call_args_list == [
        call(UserPoolId="us-east-1_TESTPOOL", Limit=60),
        call(UserPoolId="us-east-1_TESTPOOL", Limit=60, PaginationToken="tok2"),
    ]


def test_list_users_returns_collected_users_on_error(_cognito_configured, caplog):
    client = MagicMock()
    sdk_method = client.list_users
    sdk_method.side_effect = [
        {"Users": [{"Username": "u1"}], "PaginationToken": "tok2"},
        Exception("Cognito unavailable"),
    ]
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(cognito.list_users())

    assert result == [{"Username": "u1"}]
    assert "Cognito list_users failed: Cognito unavailable" in caplog.messages


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        (
            {"temporary_password": "Temp-123!", "message_action": "RESEND"},
            {"TemporaryPassword": "Temp-123!", "MessageAction": "RESEND"},
        ),
        ({}, {"MessageAction": "SUPPRESS"}),
    ],
)
def test_admin_create_user_wraps_admin_create_user(
    _cognito_configured, kwargs, expected
):
    client = MagicMock()
    sdk_method = client.admin_create_user
    sdk_method.return_value = {"User": {"Username": "a@b.com"}}
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(cognito.admin_create_user(email="a@b.com", **kwargs))

    assert result is sdk_method.return_value
    sdk_method.assert_called_once_with(
        UserPoolId="us-east-1_TESTPOOL",
        Username="a@b.com",
        UserAttributes=[{"Name": "email", "Value": "a@b.com"}],
        **expected,
    )
