"""Tests for the Linear -> Mnemosyne importer and verification diff."""

import asyncio
from unittest.mock import AsyncMock, patch

import linear_importer
import pytest
from linear_importer import (
    _to_import_payload,
    run_import,
    run_import_and_verify,
    verify,
)


def _issue(
    identifier,
    title="T",
    state="Backlog",
    priority=2,
    labels=None,
    parent=None,
):
    return {
        "identifier": identifier,
        "title": title,
        "description": "",
        "state": state,
        "priority": priority,
        "assignee": None,
        "parent": parent,
        "url": None,
        "labels": labels or [],
        "linear_id": f"uuid-{identifier}",
        "comments": [],
        "created_at": None,
        "started_at": None,
        "completed_at": None,
    }


def _mnemosyne_issue(identifier, title="T", state="Backlog", priority=2, labels=None):
    return {
        "identifier": identifier,
        "title": title,
        "state": state,
        "priority": priority,
        "labels": labels or [],
    }


class TestVerify:
    def test_pass_when_matching(self):
        linear = [
            _issue("COM-1", "A", "Done", 2, ["UI"]),
            _issue("COM-2", "B", "Todo", 3, ["infra"]),
        ]
        mnemosyne = [
            _mnemosyne_issue("COM-1", "A", "Done", 2, ["UI"]),
            _mnemosyne_issue("COM-2", "B", "Todo", 3, ["infra"]),
        ]
        report = verify(linear, mnemosyne)
        assert report["pass"] is True
        assert report["mismatches"] == []
        assert report["linear_count"] == 2
        assert report["identifier_min"] == 1
        assert report["identifier_max"] == 2

    def test_fail_on_count_mismatch(self):
        linear = [_issue("COM-1"), _issue("COM-2")]
        mnemosyne = [_mnemosyne_issue("COM-1")]
        report = verify(linear, mnemosyne)
        assert report["pass"] is False
        assert any("Total count" in m for m in report["mismatches"])

    def test_fail_on_state_count_mismatch(self):
        linear = [_issue("COM-1", state="Done"), _issue("COM-2", state="Todo")]
        mnemosyne = [
            _mnemosyne_issue("COM-1", state="Done"),
            _mnemosyne_issue("COM-2", state="Done"),
        ]
        report = verify(linear, mnemosyne)
        assert report["pass"] is False
        assert any("'Todo'" in m for m in report["mismatches"])

    def test_fail_on_identifier_missing(self):
        linear = [_issue("COM-1"), _issue("COM-2"), _issue("COM-3")]
        mnemosyne = [_mnemosyne_issue("COM-1"), _mnemosyne_issue("COM-3")]
        report = verify(linear, mnemosyne)
        assert report["pass"] is False
        assert any("COM-2" in m for m in report["mismatches"])

    def test_fail_on_field_mismatch(self):
        linear = [_issue("COM-1", title="Correct", state="Done", priority=1)]
        mnemosyne = [_mnemosyne_issue("COM-1", title="Wrong", state="Done", priority=1)]
        report = verify(linear, mnemosyne)
        assert report["pass"] is False
        assert any("title" in m for m in report["mismatches"])

    def test_labels_order_insensitive(self):
        linear = [_issue("COM-1", labels=["UI", "infra"])]
        mnemosyne = [_mnemosyne_issue("COM-1", labels=["infra", "UI"])]
        report = verify(linear, mnemosyne)
        assert report["pass"] is True


class TestToImportPayload:
    def test_maps_parent_to_parent_id(self):
        payload = _to_import_payload(_issue("COM-1", parent="COM-99"))
        assert payload["parent_id"] == "COM-99"
        assert "parent" not in payload
        assert payload["linear_id"] == "uuid-COM-1"
        assert payload["state"] == "Backlog"

    def test_defaults_missing_state(self):
        payload = _to_import_payload({"identifier": "COM-1", "state": None})
        assert payload["state"] == "Backlog"


class TestRunImport:
    def test_chunks_and_sums(self, monkeypatch):
        issues = [_issue(f"COM-{i}") for i in range(1, 251)]
        monkeypatch.setattr(
            linear_importer.linear_client,
            "fetch_all_issues",
            AsyncMock(return_value=issues),
        )
        import_mock = AsyncMock(
            side_effect=[
                {"imported": 100, "updated": 0, "total": 100},
                {"imported": 100, "updated": 0, "total": 100},
                {"imported": 50, "updated": 0, "total": 50},
            ]
        )
        monkeypatch.setattr(
            linear_importer.mnemosyne_client, "import_issues", import_mock
        )

        result = asyncio.run(run_import())
        assert result == {"imported": 250, "updated": 0, "total": 250}
        assert import_mock.await_count == 3

    def test_empty_returns_zero(self, monkeypatch):
        monkeypatch.setattr(
            linear_importer.linear_client,
            "fetch_all_issues",
            AsyncMock(return_value=[]),
        )
        result = asyncio.run(run_import())
        assert result == {"imported": 0, "updated": 0, "total": 0}


class TestRunImportAndVerify:
    def test_attaches_import_summary(self, monkeypatch):
        monkeypatch.setattr(
            linear_importer,
            "run_import",
            AsyncMock(return_value={"imported": 1, "updated": 0, "total": 1}),
        )
        monkeypatch.setattr(
            linear_importer,
            "run_verification",
            AsyncMock(
                return_value={
                    "pass": True,
                    "linear_count": 1,
                    "mnemosyne_count": 1,
                }
            ),
        )
        report = asyncio.run(run_import_and_verify())
        assert report["import"] == {"imported": 1, "updated": 0, "total": 1}
        assert report["pass"] is True


@pytest.fixture(autouse=True)
def _set_internal_api_key(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "api_key", "test-api-key")


def test_import_linear_route_registered(app):
    assert "/api/v1/internal/import-linear" in {route.path for route in app.routes}


def test_import_linear_route_returns_result(client, headers):
    with patch(
        "src.main.run_import_and_verify", new=AsyncMock(return_value={"pass": True})
    ):
        response = client.post("/api/v1/internal/import-linear", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"pass": True}


def test_import_linear_route_requires_api_key(client):
    assert client.post("/api/v1/internal/import-linear").status_code == 401


def test_import_linear_route_error_returns_502(client, headers):
    with patch(
        "src.main.run_import_and_verify",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        response = client.post("/api/v1/internal/import-linear", headers=headers)
    assert response.status_code == 502
    assert response.json()["detail"] == "boom"
