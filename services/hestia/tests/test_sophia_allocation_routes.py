import asyncio
import logging
from copy import deepcopy
from unittest.mock import AsyncMock, Mock, call, patch

import pytest
import scope_profiles
import sophia_routes
from fastapi import HTTPException
from pydantic import ValidationError
from scope_profile_schema import validate_allocations

PATH = "/api/v1/oracle/scope/profiles/allocations"
STORED = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}


@pytest.fixture
def allocation_store(monkeypatch):
    store = {"item": None, "audit": AsyncMock(), "put_calls": []}

    async def get_item(app, item_id):
        return deepcopy(store["item"])

    async def put_item(app, item_id, **fields):
        store["put_calls"].append((app, item_id, deepcopy(fields)))
        store["item"] = deepcopy(fields)
        return deepcopy(store["item"])

    monkeypatch.setattr(scope_profiles, "get_item", get_item)
    monkeypatch.setattr(scope_profiles, "put_item", put_item)
    monkeypatch.setattr(scope_profiles, "record_allocation_change", store["audit"])
    return store


def test_get_allocations_returns_defaults_when_unset(
    client, admin_headers, allocation_store, monkeypatch
):
    assert allocation_store["item"] is None
    monkeypatch.setattr(
        scope_profiles,
        "get_scope",
        AsyncMock(return_value={"scope_text": "", "in_scope": [], "out_of_scope": []}),
    )
    with (
        patch("src.main.list_profiles", new=AsyncMock(return_value=[])),
        patch("src.main.get_active_profile", new=AsyncMock(return_value="admin")),
    ):
        response = client.get("/api/v1/oracle/scope/profiles", headers=admin_headers)

    assert response.status_code == 200
    assert response.json()["allocations"] == STORED


def test_valid_allocation_put_echoes_persisted_values_and_logs(
    client, admin_headers, allocation_store, caplog
):
    allocation_store["item"] = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "version": 1,
    }
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}

    with caplog.at_level(logging.INFO, logger="sophia_routes"):
        response = client.put(PATH, json=allocations, headers=admin_headers)

    assert response.status_code == 200
    [(app, item_id, fields)] = allocation_store["put_calls"]
    assert (app, item_id) == ("oracle-scope-profiles", "profiles")
    persisted = fields["allocations"]
    assert response.json() == persisted == allocations
    assert (
        "sophia_routes",
        logging.INFO,
        f"Updated scope allocations: {persisted}",
    ) in caplog.record_tuples


def test_valid_allocation_put_emits_single_audit_entry(
    client, admin_headers, allocation_store
):
    allocation_store["item"] = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "version": 1,
    }
    allocations = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}

    response = client.put(PATH, json=allocations, headers=admin_headers)

    assert response.status_code == 200
    allocation_store["audit"].assert_awaited_once_with(
        actor="admin", old_allocations=STORED, new_allocations=allocations
    )


def test_invalid_allocation_put_emits_no_audit(client, admin_headers, allocation_store):
    original = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "allocations": STORED,
        "version": 1,
    }
    allocation_store["item"] = deepcopy(original)

    response = client.put(
        PATH,
        json={"admin": 31, "vimalmenon": 30, "completeautomate": 39},
        headers=admin_headers,
    )

    assert response.status_code == 422
    allocation_store["audit"].assert_not_awaited()
    assert allocation_store["item"] == original


@pytest.mark.parametrize(
    ("payload", "expected_errors"),
    [
        (
            {**STORED, "extra": 10, "typo": 10},
            {"extra": "unknown_field", "typo": "unknown_field"},
        ),
        (
            {"admin": 31, "vimalmenon": 30, "completeautomate": 39},
            {"admin": "cross_field", "completeautomate": "cross_field"},
        ),
        ([], {"payload": "invalid_value"}),
    ],
    ids=["unknown-fields", "swing-violation", "non-object"],
)
def test_invalid_allocation_put_does_not_write(
    client, admin_headers, allocation_store, payload, expected_errors
):
    original = {
        "profiles": {"admin": {"name": "admin"}},
        "allocations": STORED,
        "version": 1,
    }
    allocation_store["item"] = deepcopy(original)

    with patch("sophia_routes.set_allocations", new=AsyncMock()) as setter:
        response = client.put(PATH, json=payload, headers=admin_headers)

    assert response.status_code == 422
    errors = response.json()["detail"]["errors"]
    assert {error["field"]: error["code"] for error in errors} == expected_errors
    setter.assert_not_awaited()
    assert allocation_store["item"] == original


@pytest.mark.parametrize(
    ("payload", "field", "code", "message"),
    [
        (
            {**STORED, "completeautomate": 49},
            "allocations",
            "cross_field",
            "allocations must sum to exactly 100 (got 99)",
        ),
        (
            {**STORED, "admin": "twenty"},
            "admin",
            "invalid_type",
            "allocation for 'admin' must be an integer",
        ),
    ],
    ids=["sum-99", "invalid-type"],
)
def test_invalid_allocation_put_returns_validation_message(
    client, admin_headers, allocation_store, payload, field, code, message
):
    original = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "allocations": STORED,
        "version": 1,
    }
    allocation_store["item"] = deepcopy(original)

    response = client.put(PATH, json=payload, headers=admin_headers)

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert message in detail["message"]
    assert {"field": field, "code": code, "message": message} in detail["errors"]
    assert message in response.text
    assert allocation_store["put_calls"] == []
    assert allocation_store["item"] == original


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            ValueError("allocations_map rejected by schema"),
            "allocations_map rejected by schema",
        ),
        (
            ValidationError.from_exception_data(
                "Allocations",
                [{"type": "int_parsing", "loc": ("admin",), "input": "twenty"}],
            ),
            "Input should be a valid integer",
        ),
    ],
    ids=["value-error", "pydantic-validation-error"],
)
def test_allocation_schema_exceptions_return_4xx(
    client, admin_headers, allocation_store, error, message
):
    with (
        patch("sophia_routes.validate_allocations", new=Mock(side_effect=error)),
        patch("sophia_routes.get_stored_allocations", new=AsyncMock(return_value=None)),
    ):
        response = client.put(
            PATH,
            json={"admin": 25, "vimalmenon": 30, "completeautomate": 45},
            headers=admin_headers,
        )

    assert 400 <= response.status_code < 500
    assert message in response.json()["detail"]
    assert message in response.text
    assert allocation_store["put_calls"] == []


def test_put_handler_reads_stored_allocations_via_get_item_and_passes_to_validate():
    stored_collection = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "allocations": STORED,
        "version": 1,
    }
    body = {"admin": 30, "vimalmenon": 30, "completeautomate": 40}

    with (
        patch.object(
            scope_profiles, "get_item", new=AsyncMock(return_value=stored_collection)
        ) as get_item,
        patch.object(
            scope_profiles, "put_item", new=AsyncMock(return_value={})
        ) as put_item,
        patch.object(scope_profiles, "record_allocation_change", new=AsyncMock()),
        patch.object(
            sophia_routes, "validate_allocations", new=Mock(wraps=validate_allocations)
        ) as validator,
    ):
        result = asyncio.run(sophia_routes.update_oracle_scope_allocations(body))

    # The handler reads before validation, and the setter reloads before writing.
    assert get_item.await_args_list == [call("oracle-scope-profiles", "profiles")] * 2
    validator.assert_called_once()
    assert validator.call_args.args[0] == body
    assert validator.call_args.kwargs["current"] == STORED
    assert validator.call_args.kwargs["names"] == scope_profiles.ALLOCATION_NAMES
    put_item.assert_awaited_once()
    assert put_item.await_args.args[:2] == ("oracle-scope-profiles", "profiles")
    assert put_item.await_args.kwargs["allocations"] == body
    assert result.model_dump() == body


def test_put_handler_rejection_raises_422_with_guardrail_detail_and_no_write():
    stored_collection = {
        "profiles": {"admin": {"name": "admin"}},
        "active_profile": "admin",
        "allocations": STORED,
        "version": 1,
    }
    body = {"admin": 31, "vimalmenon": 30, "completeautomate": 39}

    with (
        patch.object(
            scope_profiles, "get_item", new=AsyncMock(return_value=stored_collection)
        ) as get_item,
        patch.object(
            scope_profiles, "put_item", new=AsyncMock(return_value={})
        ) as put_item,
        patch.object(scope_profiles, "record_allocation_change", new=AsyncMock()),
        pytest.raises(HTTPException) as excinfo,
    ):
        asyncio.run(sophia_routes.update_oracle_scope_allocations(body))

    assert excinfo.value.status_code == 422
    errors = excinfo.value.detail["errors"]
    assert any("change by more than 10 points" in error["message"] for error in errors)
    assert errors[0]["field"] in {"admin", "completeautomate"}
    get_item.assert_awaited_once_with("oracle-scope-profiles", "profiles")
    put_item.assert_not_awaited()


def test_put_handler_with_unset_stored_allocations_passes_none_current():
    body = {"admin": 50, "vimalmenon": 20, "completeautomate": 30}
    # Give the setter an existing profile on reload to avoid a bootstrap write.
    existing_collection = {"profiles": {"admin": {"name": "admin"}}}

    with (
        patch.object(
            scope_profiles,
            "get_item",
            new=AsyncMock(side_effect=[None, existing_collection]),
        ),
        patch.object(
            scope_profiles, "put_item", new=AsyncMock(return_value={})
        ) as put_item,
        patch.object(scope_profiles, "record_allocation_change", new=AsyncMock()),
        patch.object(
            sophia_routes, "validate_allocations", new=Mock(wraps=validate_allocations)
        ) as validator,
    ):
        asyncio.run(sophia_routes.update_oracle_scope_allocations(body))

    assert validator.call_args.kwargs["current"] is None
    put_item.assert_awaited_once()
    assert put_item.await_args.kwargs["allocations"] == body
