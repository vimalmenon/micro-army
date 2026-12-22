import asyncio
import hashlib
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import code_coverage
import pytest
import sophia_routes


@pytest.fixture
def offline_startup(app, monkeypatch):
    @asynccontextmanager
    async def lifespan(_app):
        yield

    monkeypatch.setattr(app.router, "lifespan_context", lifespan)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(
        code_coverage.settings, "code_analysis_cache_dir", str(tmp_path)
    )
    return tmp_path


@pytest.fixture
def stored(monkeypatch):
    rows = {}

    async def query(app):
        assert app == code_coverage.CODE_COVERAGE_APP
        return list(rows.values())

    async def put(app, id_, **fields):
        assert app == code_coverage.CODE_COVERAGE_APP
        rows[id_] = {"app": app, "id": id_, **fields}
        return rows[id_]

    monkeypatch.setattr(code_coverage, "query_items", query)
    monkeypatch.setattr(code_coverage, "put_item", put)
    return rows


def write_file(root, path, data=b"test\n"):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(data)
    return file


def test_sync_inventory_walks_only_eligible_files(cache):
    expected = {
        "micro-army:services/hestia/src/foo.py": b"import os\r\n",
        "micro-army:services/hestia/tool.ts": b"export {};\n",
        "web:apps/admin/src/App.tsx": b"export default App;\n",
        "web:apps/admin/src/main.ts": b"export const main = 1;\n",
    }
    for unit_id, data in reversed(expected.items()):
        repo, path = unit_id.split(":", 1)
        write_file(cache, f"{repo}/{path}", data)
    for directory in ("node_modules", "__pycache__", "dist", "build", ".venv", ".next"):
        write_file(cache, f"micro-army/services/hestia/src/{directory}/nested/skip.py")
    write_file(cache, "micro-army/services/hestia/src/skip.txt")
    write_file(cache, "micro-army/shared/skip.py")
    outside = write_file(cache, "web/apps/public/src/skip.ts")
    (cache / "web/apps/admin/linked").symlink_to(
        outside.parent, target_is_directory=True
    )

    with (
        patch.object(code_coverage, "query_items", AsyncMock(return_value=[])) as query,
        patch.object(code_coverage, "put_item", AsyncMock(return_value={})) as put,
    ):
        rows = asyncio.run(code_coverage.sync_inventory())

    assert code_coverage.CODE_COVERAGE_APP == "code-coverage"
    query.assert_awaited_once_with(code_coverage.CODE_COVERAGE_APP)
    assert [row["unit_id"] for row in rows] == list(expected)
    assert put.await_count == len(rows)
    updated_at = rows[0]["updated_at"]
    assert datetime.fromisoformat(updated_at).utcoffset() == timedelta(0)
    for row in rows:
        unit_id = row["unit_id"]
        repo, path = unit_id.split(":", 1)
        assert row == {
            "unit_id": unit_id,
            "repo": repo,
            "path": path,
            "sha": hashlib.sha256(expected[unit_id]).hexdigest(),
            "state": "unknown",
            "analysed_sha": None,
            "last_analysed_at": None,
            "findings_count": 0,
            "updated_at": updated_at,
        }
        put.assert_any_await(code_coverage.CODE_COVERAGE_APP, unit_id, **row)


def test_sync_inventory_transitions_from_unknown_to_analysed_to_stale(cache, stored):
    file = write_file(cache, "micro-army/services/foo.py")
    (unknown,) = asyncio.run(code_coverage.sync_inventory())
    assert unknown["state"] == "unknown"
    analysis = {
        "analysed_sha": unknown["sha"],
        "last_analysed_at": "2026-12-22T10:00:00+00:00",
        "findings_count": 4,
    }
    stored[unknown["unit_id"]].update(analysis)

    (analysed,) = asyncio.run(code_coverage.sync_inventory())
    assert analysed["state"] == "analysed"
    assert analysed["sha"] == unknown["sha"]
    assert {key: analysed[key] for key in analysis} == analysis

    file.write_bytes(b"changed\n")
    (stale,) = asyncio.run(code_coverage.sync_inventory())
    assert stale["state"] == "stale"
    assert stale["sha"] == hashlib.sha256(b"changed\n").hexdigest()
    assert stale["sha"] != stale["analysed_sha"]
    assert {key: stale[key] for key in analysis} == analysis


def test_sync_inventory_removes_and_revives_units(cache, stored):
    vanished = write_file(cache, "micro-army/services/vanished.py")
    write_file(cache, "micro-army/services/remaining.py")
    remaining, original = asyncio.run(code_coverage.sync_inventory())
    vanished_id = original["unit_id"]

    vanished.unlink()
    (active,) = asyncio.run(code_coverage.sync_inventory())
    assert active["unit_id"] == remaining["unit_id"]
    assert stored[vanished_id] == {
        "app": code_coverage.CODE_COVERAGE_APP,
        "id": vanished_id,
        **original,
        "state": "removed",
        "updated_at": active["updated_at"],
    }
    coverage = asyncio.run(code_coverage.compute_coverage())
    assert coverage["total_units"] == coverage["unknown"] == 1
    assert coverage["pct_unknown"] == 100.0
    removed_row = stored[vanished_id]
    asyncio.run(code_coverage.sync_inventory())
    assert stored[vanished_id] is removed_row

    vanished.write_bytes(b"test\n")
    _, revived = asyncio.run(code_coverage.sync_inventory())
    assert revived["unit_id"] == vanished_id
    assert revived["state"] == stored[vanished_id]["state"] == "unknown"


def test_sync_inventory_leaves_missing_repo_scope_untouched(cache, stored):
    write_file(cache, "micro-army/services/current.py")
    web_id = "web:apps/admin/previous.ts"
    web_row = stored[web_id] = {"id": web_id, "repo": "web"}
    legacy_id = "micro-army:services/previous.py"
    stored[legacy_id] = {"id": legacy_id}

    (active,) = asyncio.run(code_coverage.sync_inventory())

    assert stored[web_id] is web_row
    assert stored[legacy_id] == {
        "app": code_coverage.CODE_COVERAGE_APP,
        "id": legacy_id,
        "unit_id": legacy_id,
        "repo": "micro-army",
        "path": "services/previous.py",
        "sha": "",
        "state": "removed",
        "analysed_sha": None,
        "last_analysed_at": None,
        "findings_count": 0,
        "updated_at": active["updated_at"],
    }


@pytest.mark.parametrize("kind", ["unset", "missing", "empty"])
def test_sync_inventory_does_not_access_storage_without_scopes(
    tmp_path, monkeypatch, kind
):
    root = {"unset": "", "missing": str(tmp_path / "missing"), "empty": str(tmp_path)}
    monkeypatch.setattr(code_coverage.settings, "code_analysis_cache_dir", root[kind])
    with (
        patch.object(code_coverage, "query_items", AsyncMock()) as query,
        patch.object(code_coverage, "put_item", AsyncMock()) as put,
    ):
        assert asyncio.run(code_coverage.sync_inventory()) == []

    query.assert_not_called()
    put.assert_not_called()


def test_compute_coverage_empty():
    with patch.object(
        code_coverage, "query_items", AsyncMock(return_value=[])
    ) as query:
        coverage = asyncio.run(code_coverage.compute_coverage())

    query.assert_awaited_once_with(code_coverage.CODE_COVERAGE_APP)
    assert coverage == {
        "total_units": 0,
        "analysed": 0,
        "stale": 0,
        "unknown": 0,
        "pct_analysed": 0.0,
        "pct_stale": 0.0,
        "pct_unknown": 0.0,
        "last_sweep_at": None,
    }


def test_compute_coverage_excludes_removed_but_includes_their_timestamps():
    latest = "2026-12-22T12:00:00Z"
    rows = [
        {"state": "analysed", "updated_at": "2026-12-22T13:00:00+02:00"},
        {"state": "analysed", "updated_at": "2026-12-22T11:30:00"},
        {"state": "stale", "updated_at": "invalid"},
        {"state": "unknown"},
        {"state": "removed", "updated_at": latest},
        None,
    ]
    with patch.object(code_coverage, "query_items", AsyncMock(return_value=rows)):
        coverage = asyncio.run(code_coverage.compute_coverage())

    assert coverage == {
        "total_units": 4,
        "analysed": 2,
        "stale": 1,
        "unknown": 1,
        "pct_analysed": 50.0,
        "pct_stale": 25.0,
        "pct_unknown": 25.0,
        "last_sweep_at": latest,
    }


def test_compute_coverage_rounds_percentages_and_ignores_invalid_timestamps():
    rows = [{"state": "analysed", "updated_at": "invalid"}, {"state": "other"}, {}]
    with patch.object(code_coverage, "query_items", AsyncMock(return_value=rows)):
        coverage = asyncio.run(code_coverage.compute_coverage())

    assert coverage == {
        "total_units": 3,
        "analysed": 1,
        "stale": 0,
        "unknown": 2,
        "pct_analysed": 33.33,
        "pct_stale": 0.0,
        "pct_unknown": 66.67,
        "last_sweep_at": None,
    }


@pytest.mark.usefixtures("offline_startup")
def test_code_coverage_route_returns_summary(client, admin_headers):
    sample = {
        "total_units": 1,
        "analysed": 0,
        "stale": 1,
        "unknown": 0,
        "pct_analysed": 0.0,
        "pct_stale": 100.0,
        "pct_unknown": 0.0,
        "last_sweep_at": "2026-12-22T12:00:00Z",
    }
    with patch.object(
        sophia_routes, "compute_coverage", AsyncMock(return_value=sample)
    ) as compute:
        response = client.get("/api/v1/code/coverage", headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == sample
    compute.assert_awaited_once_with()
