import logging
from threading import Lock, local
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from config import settings

logger = logging.getLogger(__name__)

# A stalled TCP connection to DynamoDB otherwise hangs a request for botocore's
# default 60s read timeout; measured 60s+ stalls in us-east-1 that surfaced as
# 10s read timeouts in hestia. Fail fast and retry instead.
DYNAMO_CLIENT_CONFIG = Config(
    connect_timeout=3,
    read_timeout=8,
    retries={"max_attempts": 4, "mode": "standard"},
    max_pool_connections=50,
)


class DynamoClient:
    _instance: "DynamoClient | None" = None

    def __new__(cls) -> "DynamoClient":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init_client()
        return cls._instance

    def _init_client(self) -> None:
        kwargs = {
            "aws_access_key_id": settings.aws_access_key_id,
            "aws_secret_access_key": settings.aws_secret_access_key,
            "region_name": settings.aws_region,
        }
        if settings.dynamo_endpoint_url:
            kwargs["endpoint_url"] = settings.dynamo_endpoint_url

        self._resource_kwargs = kwargs
        self._thread = local()
        self._resource_lock = Lock()
        logger.info("DynamoDB client configured (region=%s)", settings.aws_region)

    def _table(self, table_name: str):
        if not hasattr(self._thread, "resource"):
            # boto3.resource uses a shared default session during creation.
            with self._resource_lock:
                self._thread.resource = boto3.resource(
                    "dynamodb", **self._resource_kwargs
                )
        return self._thread.resource.Table(table_name)

    def get_item(self, table_name: str, key: dict[str, Any]) -> dict[str, Any] | None:
        try:
            resp = self._table(table_name).get_item(Key=key)
            return resp.get("Item")
        except (ClientError, BotoCoreError) as e:
            logger.error("get_item failed: %s", e)
            raise

    def put_item(self, table_name: str, item: dict[str, Any]) -> dict[str, Any]:
        try:
            self._table(table_name).put_item(Item=item)
            return item
        except (ClientError, BotoCoreError) as e:
            logger.error("put_item failed: %s", e)
            raise

    def update_item(
        self,
        table_name: str,
        key: dict[str, Any],
        update_expression: str,
        expression_attr_values: dict[str, Any],
        expression_attr_names: dict[str, str] | None = None,
        return_values: str = "ALL_NEW",
        condition_expression: str | None = None,
    ) -> dict[str, Any] | None:
        try:
            kwargs = {
                "Key": key,
                "UpdateExpression": update_expression,
                "ReturnValues": return_values,
            }
            if expression_attr_values:
                kwargs["ExpressionAttributeValues"] = expression_attr_values
            if expression_attr_names:
                kwargs["ExpressionAttributeNames"] = expression_attr_names
            if condition_expression is not None:
                kwargs["ConditionExpression"] = condition_expression
            resp = self._table(table_name).update_item(**kwargs)
            return resp.get("Attributes")
        except (ClientError, BotoCoreError) as e:
            logger.error("update_item failed: %s", e)
            raise

    def delete_item(self, table_name: str, key: dict[str, Any]) -> bool:
        try:
            self._table(table_name).delete_item(Key=key)
            return True
        except (ClientError, BotoCoreError) as e:
            logger.error("delete_item failed: %s", e)
            raise

    def query(
        self,
        table_name: str,
        key_condition_expression: str,
        expression_attr_values: dict[str, Any],
        expression_attr_names: dict[str, str] | None = None,
        filter_expression: str | None = None,
        index_name: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        try:
            kwargs = {
                "KeyConditionExpression": key_condition_expression,
                "ExpressionAttributeValues": expression_attr_values,
            }
            if expression_attr_names:
                kwargs["ExpressionAttributeNames"] = expression_attr_names
            if filter_expression:
                kwargs["FilterExpression"] = filter_expression
            if index_name:
                kwargs["IndexName"] = index_name
            if limit:
                kwargs["Limit"] = limit

            items: list[dict[str, Any]] = []
            resp = self._table(table_name).query(**kwargs)
            items.extend(resp.get("Items", []))

            while "LastEvaluatedKey" in resp:
                kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
                if limit:
                    kwargs["Limit"] = limit - len(items)
                    if kwargs["Limit"] <= 0:
                        break
                resp = self._table(table_name).query(**kwargs)
                items.extend(resp.get("Items", []))

            return items
        except (ClientError, BotoCoreError) as e:
            logger.error("query failed: %s", e)
            raise

    def scan(
        self,
        table_name: str,
        filter_expression: str | None = None,
        expression_attr_values: dict[str, Any] | None = None,
        expression_attr_names: dict[str, str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        try:
            kwargs: dict[str, Any] = {}
            if filter_expression:
                kwargs["FilterExpression"] = filter_expression
            if expression_attr_values:
                kwargs["ExpressionAttributeValues"] = expression_attr_values
            if expression_attr_names:
                kwargs["ExpressionAttributeNames"] = expression_attr_names
            if limit:
                kwargs["Limit"] = limit

            items: list[dict[str, Any]] = []
            resp = self._table(table_name).scan(**kwargs)
            items.extend(resp.get("Items", []))

            while "LastEvaluatedKey" in resp:
                kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
                if limit:
                    kwargs["Limit"] = limit - len(items)
                    if kwargs["Limit"] <= 0:
                        break
                resp = self._table(table_name).scan(**kwargs)
                items.extend(resp.get("Items", []))

            return items
        except (ClientError, BotoCoreError) as e:
            logger.error("scan failed: %s", e)
            raise
