import json
from unittest.mock import patch

import pytest
import service


def test_specs_identical_ignores_key_order_and_whitespace():
    left = {"acceptance": ["one", "two"], "meta": {"b": 2, "a": 1}}
    right = {"meta": {"a": 1, "b": 2}, "acceptance": ["one", "two"]}
    assert service.specs_are_identical(left, right) is True
    assert (
        service.specs_are_identical('{"a": 1, "b": {"c": 2}}', '{"b":{"c":2},"a":1}')
        is True
    )
    assert (
        service.specs_are_identical(
            {"text": "hello   world\n"}, {"text": "hello world"}
        )
        is True
    )
    assert service.specs_identical is service.specs_are_identical


@pytest.mark.parametrize(
    "left,right",
    [
        ({"a": 1}, {"a": 2}),
        ({"a": {"b": 1}}, {"a": {"b": 2}}),
        (["a"], ["a", "b"]),
        ({"a": 1}, {"b": 1}),
        ({"a": None}, {"a": ""}),
        (None, {"a": 1}),
    ],
)
def test_specs_not_identical_when_value_differs(left, right):
    assert service.specs_are_identical(left, right) is False


def test_update_issue_calls_specs_helper_before_write(client, headers):
    created = client.post(
        "/api/v1/issues", json={"title": "Specs helper"}, headers=headers
    )
    assert created.status_code == 201
    identifier = created.json()["identifier"]
    with patch.object(
        service, "specs_are_identical", wraps=service.specs_are_identical
    ) as compare:
        response = client.patch(
            f"/api/v1/issues/{identifier}",
            json={"description": "Updated description"},
            headers=headers,
        )
    assert response.status_code == 200
    compare.assert_called()
    assert compare.call_args.args[0] is None
