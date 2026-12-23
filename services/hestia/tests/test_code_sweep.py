import asyncio
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import code_coverage
import code_findings
import code_sweep
import pytest
import sophia_routes
from src import main


@pytest.fixture
def offline_startup(app, monkeypatch):
    @asynccontextmanager
    async def lifespan(_app):
        yield

    monkeypatch.setattr(app.router, "lifespan_context", lifespan)


@pytest.fixture
def store(monkeypatch):
    rows = {}

    async def get(app, id_):
        return rows.get((app, id_))

    async def put(app, id_, **fields):
        rows[app, id_] = {"app": app, "id": id_, **fields}
        return rows[app, id_]

    async def query(app):
        return [row for (row_app, _), row in rows.items() if row_app == app]

    monkeypatch.setattr(code_sweep, "get_item", AsyncMock(side_effect=get))
    monkeypatch.setattr(code_sweep, "put_item", AsyncMock(side_effect=put))
    monkeypatch.setattr(code_sweep, "query_items", AsyncMock(side_effect=query))
    return rows


@pytest.fixture
def inventory(store, tmp_path, monkeypatch):
    monkeypatch.setattr(code_sweep.settings, "code_analysis_cache_dir", str(tmp_path))
    rows = []
    monkeypatch.setattr(code_coverage, "sync_inventory", AsyncMock(return_value=rows))
    monkeypatch.setattr(
        code_sweep,
        "get_article",
        AsyncMock(return_value={"content": "Use focused tests."}),
    )
    monkeypatch.setattr(code_sweep, "generate_text", AsyncMock(return_value="[]"))
    monkeypatch.setattr(
        code_sweep, "upsert_finding", AsyncMock(return_value={"seen_count": 1})
    )

    def add(path, **fields):
        unit_id = f"repo:{path}"
        file = tmp_path / "repo" / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"# Source for {path}\n", encoding="utf-8")
        row = {
            "app": code_coverage.CODE_COVERAGE_APP,
            "id": unit_id,
            "unit_id": unit_id,
            "repo": "repo",
            "path": path,
            "sha": "current",
            "state": code_coverage.STATE_UNKNOWN,
            **fields,
        }
        rows.append(row)
        store[code_coverage.CODE_COVERAGE_APP, unit_id] = row.copy()
        return row

    return add


def coverage_row(store, row):
    return store[code_coverage.CODE_COVERAGE_APP, row["unit_id"]]


@pytest.mark.parametrize("iso", [False, True])
def test_active_lease_skips_without_work(store, inventory, iso):
    expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
    store[code_sweep.CODE_SWEEP_STATE_APP, code_sweep.LEASE_ID] = {
        "expires_at": (
            expiry.isoformat().replace("+00:00", "Z") if iso else expiry.timestamp()
        ),
    }
    inventory("eligible.py")

    assert asyncio.run(code_sweep.run_sweep()) == {"skipped": "lease held"}
    code_coverage.sync_inventory.assert_not_awaited()
    code_sweep.get_article.assert_not_awaited()
    code_sweep.generate_text.assert_not_awaited()
    code_sweep.upsert_finding.assert_not_awaited()
    code_sweep.put_item.assert_not_awaited()


def test_expired_lease_is_replaced_and_held_after_completion(store, inventory):
    lease_key = (code_sweep.CODE_SWEEP_STATE_APP, code_sweep.LEASE_ID)
    store[lease_key] = {"expires_at": time.time() - 1}
    record = asyncio.run(code_sweep.run_sweep())

    assert record == {
        "run_id": store[lease_key]["owner"],
        "started_at": store[lease_key]["started_at"],
        "finished_at": record["finished_at"],
        "units_processed": 0,
        "findings_new": 0,
        "findings_updated": 0,
        "errors": 0,
        "partial": False,
    }
    assert store[lease_key]["expires_at"] > time.time()
    assert isinstance(store[lease_key]["expires_at"], int)
    saved = store[code_sweep.CODE_SWEEP_RUNS_APP, record["run_id"]]
    assert saved == {
        "app": code_sweep.CODE_SWEEP_RUNS_APP,
        "id": record["run_id"],
        **record,
    }
    assert asyncio.run(code_sweep.run_sweep()) == {"skipped": "lease held"}
    assert code_sweep.put_item.await_count == 2
    code_coverage.sync_inventory.assert_awaited_once()
    code_sweep.get_article.assert_not_awaited()


def test_unchanged_sha_is_not_reanalysed(store, inventory):
    unchanged = inventory(
        "same.py", state=code_coverage.STATE_STALE, analysed_sha="current"
    )
    changed = inventory(
        "changed.py", state=code_coverage.STATE_STALE, analysed_sha="old"
    )
    code_sweep.generate_text.return_value = '{"findings": [{"rule_id": "dead-export"}]}'

    record = asyncio.run(code_sweep.run_sweep())

    assert record["units_processed"] == 1
    assert coverage_row(store, unchanged) == unchanged
    assert coverage_row(store, changed)["state"] == code_coverage.STATE_ANALYSED
    code_sweep.generate_text.assert_awaited_once()
    code_sweep.upsert_finding.assert_awaited_once()
    assert code_sweep.upsert_finding.await_args.args[0]["unit_id"] == changed["unit_id"]


def test_max_units_prioritizes_never_analysed_then_oldest(store, inventory):
    newest = inventory("a.py", last_analysed_at="2026-02-01T00:00:00+00:00")
    oldest = inventory("b.py", last_analysed_at="2026-01-01T00:00:00+00:00")
    never = inventory("c.py", last_analysed_at=None)

    record = asyncio.run(code_sweep.run_sweep(max_units=2))

    assert record["units_processed"] == 2
    assert record["partial"] is False
    assert coverage_row(store, newest) == newest
    assert [
        call.args[1]
        for call in code_sweep.put_item.await_args_list
        if call.args[0] == code_coverage.CODE_COVERAGE_APP
    ] == [never["unit_id"], oldest["unit_id"]]
    code_sweep.get_article.assert_awaited_once_with("coding-standards")


def test_budget_cuts_batch_short(store, inventory, monkeypatch):
    first = inventory("a.py")
    second = inventory("b.py")
    monotonic = Mock(side_effect=[0, 0, 1000])
    monkeypatch.setattr(
        code_sweep, "time", SimpleNamespace(time=time.time, monotonic=monotonic)
    )

    record = asyncio.run(code_sweep.run_sweep(budget_seconds=10))

    assert record["partial"] is True
    assert store[code_sweep.CODE_SWEEP_RUNS_APP, record["run_id"]]["partial"] is True
    assert record["units_processed"] == 1
    assert coverage_row(store, first)["state"] == code_coverage.STATE_ANALYSED
    assert coverage_row(store, second) == second
    code_sweep.generate_text.assert_awaited_once()
    assert monotonic.call_count == 3


def test_unit_failure_does_not_abort_next_unit(store, inventory, caplog):
    failed = inventory("a.py")
    succeeded = inventory("b.py")
    code_sweep.upsert_finding.side_effect = [RuntimeError("finding store unavailable")]
    code_sweep.generate_text.side_effect = ['[{"rule_id": "dead-export"}]', "[]"]

    with caplog.at_level("ERROR", logger="code_sweep"):
        record = asyncio.run(code_sweep.run_sweep())

    assert record["errors"] == 1
    assert record["units_processed"] == 1
    assert coverage_row(store, failed) == failed
    assert coverage_row(store, succeeded)["state"] == code_coverage.STATE_ANALYSED
    assert "unit repo:a.py failed: finding store unavailable" in caplog.text


def test_findings_payload_counts_and_coverage_update(store, inventory):
    row = inventory("check.py", extra_field="preserved")
    findings = [
        {
            "file": row["path"],
            "line": "3",
            "rule_id": "todo-fixme-marker",
            "category": "gap",
            "severity": "low",
            "title": "Open TODO",
            "evidence": "# TODO",
            "what_to_fix": "Resolve the TODO",
            "suggested_ticket_title": "Resolve open TODO",
            "suggested_ticket_description": "Replace the placeholder.",
        },
        {"rule_id": "duplicated-helper", "line": "not a line", "severity": "invalid"},
    ]
    code_sweep.generate_text.return_value = (
        f"```json\n{json.dumps({'findings': findings})}\n```"
    )
    code_sweep.upsert_finding.side_effect = [{"seen_count": 1}, {"seen_count": 2}]

    record = asyncio.run(code_sweep.run_sweep())

    assert (record["findings_new"], record["findings_updated"], record["errors"]) == (
        1,
        1,
        0,
    )
    first, second = [call.args[0] for call in code_sweep.upsert_finding.await_args_list]
    assert first == {
        **findings[0],
        "line": 3,
        "repo": row["repo"],
        "unit_id": row["unit_id"],
        "sweep_run_id": record["run_id"],
        "fingerprint": code_findings.fingerprint(
            "todo-fixme-marker", row["unit_id"], "check.py:3"
        ),
    }
    assert (second["file"], second["line"], second["category"], second["severity"]) == (
        row["path"],
        0,
        "duplication",
        "low",
    )
    prompt = code_sweep.generate_text.await_args.args[0]
    assert "# Source for check.py" in prompt
    assert "Use focused tests." in prompt
    assert code_sweep.RULE_CATALOG[0]["rule_id"] in prompt
    saved = coverage_row(store, row)
    assert saved["state"] == code_coverage.STATE_ANALYSED
    assert saved["analysed_sha"] == row["sha"]
    assert datetime.fromisoformat(saved["last_analysed_at"]).utcoffset() == timedelta(0)
    assert saved["findings_count"] == 2
    assert saved["extra_field"] == "preserved"


def test_list_sweep_runs_newest_first_and_limited(store):
    app = code_sweep.CODE_SWEEP_RUNS_APP
    store[app, "old"] = {"app": app, "id": "old", "finished_at": "2026-01-01"}
    store[app, "new"] = {"app": app, "run_id": "new", "started_at": "2026-02-01"}
    store[app, "invalid"] = None
    store[code_sweep.CODE_SWEEP_STATE_APP, "ignored"] = {"started_at": "2026-03-01"}

    runs = asyncio.run(code_sweep.list_sweep_runs(limit=None))

    assert [row["run_id"] for row in runs] == ["new", "old"]
    assert all("app" not in row for row in runs)
    assert asyncio.run(code_sweep.list_sweep_runs(limit=1)) == runs[:1]


@pytest.mark.usefixtures("offline_startup")
def test_sweep_runs_admin_route(client, admin_headers, monkeypatch):
    runs = [{"run_id": "run-1"}]
    listing = AsyncMock(return_value=runs)
    monkeypatch.setattr(sophia_routes, "list_sweep_runs", listing)

    response = client.get("/api/v1/code/sweep-runs?limit=3", headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {"items": runs}
    listing.assert_awaited_once_with(limit=3)


@pytest.mark.usefixtures("offline_startup")
def test_internal_sweep_route_requires_key_and_returns_run(client, monkeypatch):
    record = {"run_id": "run-1", "units_processed": 3}
    sweep = AsyncMock(return_value=record)
    monkeypatch.setattr(main.settings, "api_key", "test-api-key")
    monkeypatch.setattr(main, "run_sweep", sweep)
    route = "/api/v1/internal/code-analysis/sweep"

    assert client.post(route).status_code == 401
    sweep.assert_not_awaited()
    response = client.post(route, headers={"X-API-Key": "test-api-key"})

    assert response.status_code == 200
    assert response.json() == record
    sweep.assert_awaited_once_with()
