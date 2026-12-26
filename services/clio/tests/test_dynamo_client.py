"""Tests for DynamoClient — all AWS calls are mocked."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from unittest.mock import AsyncMock, MagicMock, patch

import botocore
import main
import pytest
from dynamo_client import DYNAMO_CLIENT_CONFIG, DynamoClient


@pytest.fixture(autouse=True)
def reset_singleton():
    DynamoClient._instance = None
    yield


@pytest.fixture
def mock_boto3():
    """Mock boto3.resource and all DynamoDB table methods."""
    with patch("dynamo_client.boto3") as mock_boto3:
        # Mock table methods
        mock_table = MagicMock()
        mock_table.get_item.return_value = {
            "Item": {"app": "message", "id": "abc", "data": "hello"}
        }
        mock_table.put_item.return_value = {}
        mock_table.update_item.return_value = {
            "Attributes": {"app": "message", "data": "updated"}
        }
        mock_table.delete_item.return_value = {}
        mock_table.query.return_value = {"Items": [{"app": "q1"}, {"app": "q2"}]}
        mock_table.scan.return_value = {"Items": [{"app": "s1"}, {"app": "s2"}]}

        # Mock resource
        mock_resource = MagicMock()
        mock_resource.Table.return_value = mock_table

        class MockTable:
            name = "vimal"

        mock_resource.tables.all.return_value = [MockTable()]

        mock_boto3.resource.return_value = mock_resource

        yield {
            "boto3": mock_boto3,
            "resource": mock_resource,
            "table": mock_table,
        }


class TestDynamoClientSingleton:
    def test_singleton_returns_same_instance(self):
        a = DynamoClient()
        b = DynamoClient()
        assert a is b

    def test_singleton_recreated_after_reset(self):
        a = DynamoClient()
        DynamoClient._instance = None
        b = DynamoClient()
        assert a is not b


class TestDynamoClientInit:
    def test_resource_is_lazy_and_reused_on_same_thread(
        self, mock_boto3, mock_settings
    ):
        with patch("dynamo_client.settings", mock_settings):
            client = DynamoClient()

        resource = mock_boto3["boto3"].resource
        resource.assert_not_called()
        client.get_item("vimal", {"app": "message", "id": "abc"})
        client.get_item("vimal", {"app": "message", "id": "def"})
        resource.assert_called_once_with(
            "dynamodb",
            aws_access_key_id="test-key",
            aws_secret_access_key="test-secret",
            region_name="us-east-1",
            endpoint_url="http://localhost:8000",
        )

    def test_init_without_endpoint(self, mock_boto3):
        s = MagicMock()
        s.aws_access_key_id = "k"
        s.aws_secret_access_key = "s"
        s.aws_region = "us-east-1"
        s.dynamo_endpoint_url = None

        with patch("dynamo_client.settings", s):
            client = DynamoClient()
            client.get_item("vimal", {"app": "message", "id": "abc"})
            mock_boto3["boto3"].resource.assert_called_once_with(
                "dynamodb",
                aws_access_key_id="k",
                aws_secret_access_key="s",
                region_name="us-east-1",
            )

    def test_workers_use_distinct_resources(self):
        resources = [MagicMock(), MagicMock()]
        for index, resource in enumerate(resources):
            resource.Table.return_value.get_item.return_value = {"Item": {"id": index}}

        barrier = Barrier(2, timeout=5)

        def read_twice():
            barrier.wait()
            return [client.get_item("vimal", {"app": "message"}) for _ in range(2)]

        with patch("dynamo_client.boto3.resource", side_effect=resources) as factory:
            client = DynamoClient()
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(read_twice) for _ in resources]
                results = [future.result() for future in futures]

        assert factory.call_count == 2
        assert sorted([item["id"] for item in result] for result in results) == [
            [0, 0],
            [1, 1],
        ]
        for resource in resources:
            assert resource.Table.return_value.get_item.call_count == 2


class TestDynamoClientMethods:
    def test_get_item_found(self, mock_boto3):
        client = DynamoClient()
        result = client.get_item("vimal", {"app": "message", "id": "abc"})
        assert result == {"app": "message", "id": "abc", "data": "hello"}
        mock_boto3["table"].get_item.assert_called_once_with(
            Key={"app": "message", "id": "abc"}
        )

    def test_get_item_not_found(self, mock_boto3):
        mock_boto3["table"].get_item.return_value = {}
        client = DynamoClient()
        result = client.get_item("vimal", {"app": "missing"})
        assert result is None

    def test_get_item_raises_on_error(self, mock_boto3):
        mock_boto3["table"].get_item.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "InternalServerError"}}, "GetItem"
        )
        client = DynamoClient()
        with pytest.raises(botocore.exceptions.ClientError):
            client.get_item("vimal", {"app": "abc"})

    def test_put_item(self, mock_boto3):
        client = DynamoClient()
        item = {"app": "message", "id": "abc", "name": "test"}
        result = client.put_item("vimal", item)
        assert result == item
        mock_boto3["table"].put_item.assert_called_once_with(Item=item)

    def test_update_item(self, mock_boto3):
        client = DynamoClient()
        result = client.update_item(
            "vimal",
            key={"app": "message", "id": "abc"},
            update_expression="SET #n = :v",
            expression_attr_values={":v": "updated"},
            expression_attr_names={"#n": "name"},
        )
        assert result == {"app": "message", "data": "updated"}
        mock_boto3["table"].update_item.assert_called_once_with(
            Key={"app": "message", "id": "abc"},
            UpdateExpression="SET #n = :v",
            ExpressionAttributeValues={":v": "updated"},
            ExpressionAttributeNames={"#n": "name"},
            ReturnValues="ALL_NEW",
        )

    def test_update_item_without_attr_names(self, mock_boto3):
        client = DynamoClient()
        client.update_item(
            "vimal",
            key={"app": "message", "id": "abc"},
            update_expression="SET data = :v",
            expression_attr_values={":v": "val"},
        )
        mock_boto3["table"].update_item.assert_called_once_with(
            Key={"app": "message", "id": "abc"},
            UpdateExpression="SET data = :v",
            ExpressionAttributeValues={":v": "val"},
            ReturnValues="ALL_NEW",
        )
        # ExpressionAttributeNames should NOT be in the call kwargs
        call_kwargs = mock_boto3["table"].update_item.call_args.kwargs
        assert "ExpressionAttributeNames" not in call_kwargs

    def test_conditional_remove_without_attr_values(self, mock_boto3):
        DynamoClient().update_item(
            "vimal",
            key={"app": "po", "id": "specs:COM-1"},
            update_expression="REMOVE #completed",
            expression_attr_values={},
            expression_attr_names={"#completed": "completed_at"},
            condition_expression="attribute_not_exists(qa_verdict)",
        )
        mock_boto3["table"].update_item.assert_called_once_with(
            Key={"app": "po", "id": "specs:COM-1"},
            UpdateExpression="REMOVE #completed",
            ExpressionAttributeNames={"#completed": "completed_at"},
            ConditionExpression="attribute_not_exists(qa_verdict)",
            ReturnValues="ALL_NEW",
        )

    def test_delete_item(self, mock_boto3):
        client = DynamoClient()
        result = client.delete_item("vimal", {"app": "message", "id": "abc"})
        assert result is True
        mock_boto3["table"].delete_item.assert_called_once_with(
            Key={"app": "message", "id": "abc"}
        )

    def test_query(self, mock_boto3):
        client = DynamoClient()
        result = client.query(
            "vimal",
            key_condition_expression="app = :app",
            expression_attr_values={":app": "message"},
            index_name="gsi1",
            limit=5,
        )
        assert len(result) == 2
        mock_boto3["table"].query.assert_called_once_with(
            KeyConditionExpression="app = :app",
            ExpressionAttributeValues={":app": "message"},
            IndexName="gsi1",
            Limit=5,
        )

    def test_scan(self, mock_boto3):
        client = DynamoClient()
        result = client.scan(
            "vimal",
            filter_expression="app = :app",
            expression_attr_values={":app": "message"},
            limit=100,
        )
        assert len(result) == 2
        mock_boto3["table"].scan.assert_called_once_with(
            FilterExpression="app = :app",
            ExpressionAttributeValues={":app": "message"},
            Limit=100,
        )

    def test_scan_no_filter(self, mock_boto3):
        client = DynamoClient()
        result = client.scan("vimal")
        assert len(result) == 2
        # Called with no arguments — no kwargs should include filter/limit
        mock_boto3["table"].scan.assert_called_once_with()

    def test_query_pagination(self, mock_boto3):
        """Simulate pagination with LastEvaluatedKey."""
        first_call = {"Items": [{"app": "p1"}], "LastEvaluatedKey": {"app": "p1"}}
        second_call = {"Items": [{"app": "p2"}]}

        mock_boto3["table"].query.side_effect = [first_call, second_call]

        client = DynamoClient()
        result = client.query(
            "vimal",
            key_condition_expression="app = :app",
            expression_attr_values={":app": "message"},
        )
        assert result == [{"app": "p1"}, {"app": "p2"}]
        assert mock_boto3["table"].query.call_count == 2

    def test_scan_pagination(self, mock_boto3):
        """Simulate pagination with LastEvaluatedKey."""
        first_call = {"Items": [{"app": "a"}], "LastEvaluatedKey": {"app": "a"}}
        second_call = {"Items": [{"app": "b"}]}

        mock_boto3["table"].scan.side_effect = [first_call, second_call]

        client = DynamoClient()
        result = client.scan("vimal")
        assert result == [{"app": "a"}, {"app": "b"}]
        assert mock_boto3["table"].scan.call_count == 2

    def test_query_pagination_limit_stops_early(self, mock_boto3):
        """Should stop paginating once limit is reached."""
        first_call = {"Items": [{"app": "p1"}], "LastEvaluatedKey": {"app": "p1"}}
        second_call = {"Items": [{"app": "p2"}], "LastEvaluatedKey": {"app": "p2"}}

        mock_boto3["table"].query.side_effect = [first_call, second_call]

        client = DynamoClient()
        result = client.query(
            "vimal",
            key_condition_expression="app = :app",
            expression_attr_values={":app": "message"},
            limit=1,
        )
        assert result == [{"app": "p1"}]
        assert mock_boto3["table"].query.call_count == 1  # Second page not fetched


def test_backfill_apply_updates_empty_and_missing_acceptance_criteria(monkeypatch):
    stories = [
        {"app": "story", "id": "S-1"},
        {"app": "story", "id": "S-2", "acceptance_criteria": None},
        {"app": "story", "id": "S-3", "acceptance_criteria": ""},
        {"app": "story", "id": "S-4", "acceptance_criteria": "   "},
    ]
    update = AsyncMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main.storage, "update_item", update)

    applied = asyncio.run(main.apply_backfill_updates(apply=True, stories=stories))

    assert applied == 4
    assert update.await_count == 4
    assert [call.kwargs["key"] for call in update.await_args_list] == [
        {"app": "story", "id": sid} for sid in ("S-1", "S-2", "S-3", "S-4")
    ]
    for call in update.await_args_list:
        assert call.args[0] == main.settings.dynamo_table_name
        assert call.kwargs["expression_attr_values"][":criteria"] == (
            "Acceptance criteria to be defined."
        )


def test_backfill_apply_skips_populated_records_without_writing(monkeypatch):
    stories = [
        {"app": "story", "id": "S-1", "acceptance_criteria": "Existing criteria"},
        {"app": "story", "id": "S-2", "acceptance_criteria": ["Do the thing"]},
        {"app": "story", "id": "S-3", "acceptance_criteria": ("Checked",)},
    ]
    update = AsyncMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main.storage, "update_item", update)

    applied = asyncio.run(main.apply_backfill_updates(apply=True, stories=stories))

    assert applied == 0
    assert update.await_count == 0
    update.assert_not_called()


def test_backfill_updated_at_parses_as_valid_iso_timestamp(monkeypatch):
    stories = [{"app": "story", "id": "S-1", "acceptance_criteria": ""}]
    update = AsyncMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main.storage, "update_item", update)
    before = datetime.now(timezone.utc)

    applied = asyncio.run(main.apply_backfill_updates(apply=True, stories=stories))

    assert applied == 1
    updated_at = update.await_args.kwargs["expression_attr_values"][":updated_at"]
    parsed = datetime.fromisoformat(updated_at)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timedelta(0)
    assert before <= parsed <= datetime.now(timezone.utc)


def test_backfill_dry_run_performs_no_writes(monkeypatch, caplog):
    stories = [
        {"app": "story", "id": "S-1", "acceptance_criteria": ""},
        {"app": "story", "id": "S-2"},
    ]
    update = AsyncMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main.storage, "update_item", update)

    with caplog.at_level(logging.INFO, logger=main.__name__):
        applied = asyncio.run(main.apply_backfill_updates(apply=False, stories=stories))

    assert applied == 0
    assert update.await_count == 0
    update.assert_not_called()
    assert any("dry-run" in record.getMessage() for record in caplog.records)


def test_backfill_second_pass_applies_zero_updates(monkeypatch):
    stories = [
        {"app": "story", "id": "S-1", "acceptance_criteria": ""},
        {"app": "story", "id": "S-2"},
        {"app": "story", "id": "S-3", "acceptance_criteria": "Already populated"},
    ]
    by_id = {story["id"]: story for story in stories}

    async def apply_update(
        table_name, *, key, update_expression, expression_attr_values
    ):
        story = by_id[key["id"]]
        story["acceptance_criteria"] = expression_attr_values[":criteria"]
        story["updated_at"] = expression_attr_values[":updated_at"]
        return {"Attributes": story}

    update = AsyncMock(side_effect=apply_update)
    monkeypatch.setattr(main.storage, "update_item", update)

    first_pass = asyncio.run(main.apply_backfill_updates(apply=True, stories=stories))
    assert first_pass == 2
    assert update.await_count == 2

    second_pass = asyncio.run(main.apply_backfill_updates(apply=True, stories=stories))
    assert second_pass == 0
    assert update.await_count == 2
    assert by_id["S-1"]["acceptance_criteria"] == "Acceptance criteria to be defined."
    assert by_id["S-2"]["acceptance_criteria"] == "Acceptance criteria to be defined."
    assert by_id["S-3"]["acceptance_criteria"] == "Already populated"
    for story_id in ("S-1", "S-2"):
        parsed = datetime.fromisoformat(by_id[story_id]["updated_at"])
        assert parsed.utcoffset() == timedelta(0)
