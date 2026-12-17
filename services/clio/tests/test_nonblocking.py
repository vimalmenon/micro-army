import inspect

import main
import pytest


@pytest.mark.parametrize(
    "handler",
    [
        main.get_item,
        main.put_item,
        main.update_item,
        main.delete_item,
        main.query_items,
        main.scan_items,
    ],
    ids=lambda handler: handler.__name__,
)
def test_dynamo_handler_is_sync(handler):
    assert inspect.iscoroutinefunction(handler) is False


def test_health_is_async():
    assert inspect.iscoroutinefunction(main.health) is True
