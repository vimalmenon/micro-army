import asyncio
import inspect
import logging
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from auth import cognito


def test_create_user_is_typed_documented_and_snake_case():
    wrapper = cognito.create_user
    assert inspect.iscoroutinefunction(wrapper)
    assert inspect.getdoc(wrapper)
    assert wrapper.__name__ == "create_user"
    assert inspect.signature(wrapper).return_annotation is not inspect.Signature.empty


def test_create_user_logs_info_and_returns_upstream_response(_cognito_configured, caplog):
    client = MagicMock()
    client.admin_create_user.return_value = {"User": {"Username": "a@b.com"}}
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.INFO, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.create_user("a@b.com"))

    assert result == {"User": {"Username": "a@b.com"}}
    client.admin_create_user.assert_called_once_with(
        UserPoolId="us-east-1_TESTPOOL",
        Username="a@b.com",
        UserAttributes=[{"Name": "email", "Value": "a@b.com"}],
        MessageAction="SUPPRESS",
    )
    assert (
        "auth.cognito",
        logging.INFO,
        "Cognito admin_create_user called: username=a@b.com pool_id=us-east-1_TESTPOOL",
    ) in caplog.record_tuples


def test_create_user_client_error_logs_error_and_fails_soft(_cognito_configured, caplog):
    client = MagicMock()
    client.admin_create_user.side_effect = ClientError(
        {"Error": {"Code": "UsernameExistsException", "Message": "exists"}},
        "AdminCreateUser",
    )
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        caplog.at_level(logging.ERROR, logger="auth.cognito"),
    ):
        result = asyncio.run(cognito.create_user("a@b.com"))

    assert result == {}
    assert any(
        record.levelno == logging.ERROR
        and "Cognito admin_create_user failed for a@b.com" in record.getMessage()
        for record in caplog.records
    )


def test_create_user_non_client_error_propagates(_cognito_configured):
    client = MagicMock()
    client.admin_create_user.side_effect = RuntimeError("boom")
    with (
        patch.object(cognito, "_admin_client", return_value=client),
        pytest.raises(RuntimeError, match="boom"),
    ):
        asyncio.run(cognito.create_user("a@b.com"))
