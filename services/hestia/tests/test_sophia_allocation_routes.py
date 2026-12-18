import logging
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import pytest

import scope_profiles

PATH = "/api/v1/oracle/scope/profiles/allocations"
STORED = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}


@pytest.fixture
def allocation_store(monkeypatch):
    store = {"item": None, "audit": AsyncMock()}

    async def get_item(app, item_id):
        return deepcopy(store["item"])

    async def put_item(app, item_id, **fields):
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
    persisted = allocation_store["item"]["allocations"]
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
