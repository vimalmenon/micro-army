import asyncio
import inspect
from unittest.mock import MagicMock, patch

import pytest

from auth import cognito
from config import settings


def test_list_groups_is_annotated_snake_case_with_docstring():
    wrapper = cognito.list_groups
    signature = inspect.signature(wrapper)
    docstring = inspect.getdoc(wrapper)

    assert wrapper.__name__ == "list_groups"
    assert inspect.iscoroutinefunction(wrapper)
    assert all(
        param.annotation is not inspect.Parameter.empty
        for param in signature.parameters.values()
    )
    assert signature.return_annotation is not inspect.Signature.empty
    assert docstring is not None
    assert all(word in docstring for word in ("NextToken", "paginat", "group"))


def test_list_groups_paginates_next_token_until_exhausted(_cognito_configured):
    client = MagicMock()
    client.list_groups.side_effect = [
        {"Groups": [{"GroupName": "Admin"}], "NextToken": "page-2"},
        {"Groups": [{"GroupName": "operators"}], "NextToken": "page-3"},
        {"Groups": [{"GroupName": "viewers"}]},
    ]
    with patch.object(cognito, "_admin_client", return_value=client) as factory:
        result = asyncio.run(cognito.list_groups())

    assert result == [
        {"GroupName": "Admin"},
        {"GroupName": "operators"},
        {"GroupName": "viewers"},
    ]
    factory.assert_called_once()
    calls = client.list_groups.call_args_list
    assert len(calls) == 3
    assert calls[0].kwargs == {"UserPoolId": "us-east-1_TESTPOOL", "Limit": 60}
    assert calls[1].kwargs == {
        "UserPoolId": "us-east-1_TESTPOOL",
        "Limit": 60,
        "NextToken": "page-2",
    }
    assert calls[2].kwargs == {
        "UserPoolId": "us-east-1_TESTPOOL",
        "Limit": 60,
        "NextToken": "page-3",
    }


def test_list_groups_clamps_page_size_and_passes_initial_next_token(
    _cognito_configured,
):
    client = MagicMock()
    client.list_groups.return_value = {"Groups": []}
    with patch.object(cognito, "_admin_client", return_value=client):
        asyncio.run(cognito.list_groups(limit=500, next_token="start"))
        client.list_groups.assert_called_once_with(
            UserPoolId="us-east-1_TESTPOOL", Limit=60, NextToken="start"
        )
        client.list_groups.reset_mock()
        asyncio.run(cognito.list_groups(limit=0))
        client.list_groups.assert_called_once_with(
            UserPoolId="us-east-1_TESTPOOL", Limit=1
        )


def test_list_groups_requires_pool_id_before_creating_client(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    with patch.object(cognito, "_admin_client") as factory:
        with pytest.raises(RuntimeError, match="cognito_user_pool_id"):
            asyncio.run(cognito.list_groups())

    factory.assert_not_called()


def test_list_groups_handles_empty_or_missing_groups(_cognito_configured):
    client = MagicMock()
    client.list_groups.return_value = {"ResponseMetadata": {"HTTPStatusCode": 200}}
    with patch.object(cognito, "_admin_client", return_value=client):
        result = asyncio.run(cognito.list_groups())

    assert result == []
