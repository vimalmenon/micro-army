import asyncio
import copy
import re
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "clio" / "src"))
try:
    import backfill_story_structure as backfill
finally:
    # Clio and Mnemosyne both have top-level main, models, and config modules.
    sys.path.pop(0)


@pytest.fixture
def stories():
    return [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Missing criteria",
            "acceptance_criteria": "",
            "parent": "TOP",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Orphan",
            "acceptance_criteria": "Done",
            "parent": None,
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    ]


def test_dry_run_prints_before_counts_without_writes(capsys, tmp_path, stories):
    with (
        patch.object(backfill, "fetch_stories", AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", AsyncMock()) as put,
    ):
        result = asyncio.run(
            backfill.run_backfill(apply=False, wiki_path=tmp_path / "wiki.md")
        )

    put.assert_not_awaited()
    output = capsys.readouterr().out
    assert "Missing acceptance criteria: 1" in output
    assert "Unparented stories: 1" in output
    assert result["writes"] == result["placeholders"] == result["wrappers"] == 0


def test_apply_updates_stories_and_second_run_is_idempotent(tmp_path, stories):
    store = {story["id"]: copy.deepcopy(story) for story in stories}
    writes = []

    async def fetch():
        return [copy.deepcopy(value) for value in store.values()]

    async def put(item):
        store[item["id"]] = copy.deepcopy(item)
        writes.append(item["id"])
        return item

    signoff = tmp_path / "signoff.md"
    signoff.write_text(
        "## Sign-off\n\n- PO: Elara — Approved 2026-12-18\n"
        "- Oracle: Approved 2026-12-18\n",
        encoding="utf-8",
    )
    wiki = tmp_path / "wiki.md"
    with (
        patch.object(backfill, "fetch_stories", new=fetch),
        patch.object(backfill, "put_item", new=put),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
    ):
        first = asyncio.run(
            backfill.run_backfill(apply=True, signoff_path=signoff, wiki_path=wiki)
        )
        assert (
            first["placeholders"] == first["wrappers"] == first["linked_orphans"] == 1
        )
        assert first["writes"] == len(writes) == 3
        assert store["S-1"]["acceptance_criteria"] == backfill.PLACEHOLDER
        assert store["S-1"]["created_at"] == stories[0]["created_at"]
        assert (
            datetime.fromisoformat(store["S-1"]["updated_at"]).utcoffset() is not None
        )
        assert store[backfill.WRAPPER_ID]["main_story"] is True
        assert store["S-2"]["parent"] == backfill.WRAPPER_ID

        snapshot = copy.deepcopy(store)
        write_count = len(writes)
        second = asyncio.run(
            backfill.run_backfill(apply=True, signoff_path=signoff, wiki_path=wiki)
        )

    for key in ("writes", "placeholders", "wrappers", "linked_orphans"):
        assert second[key] == 0
    assert store == snapshot
    assert len(writes) == write_count


def test_apply_aborts_when_signoff_missing(tmp_path):
    wiki = tmp_path / "signoff.md"
    wiki.write_text("# No sign-off\n", encoding="utf-8")
    with (
        patch.object(backfill, "fetch_stories", AsyncMock()) as fetch,
        patch.object(backfill, "put_item", AsyncMock()) as put,
        pytest.raises(
            backfill.SignoffRequiredError,
            match=r"recorded PO and Oracle sign-off in wiki/story-structure\.md",
        ),
    ):
        asyncio.run(
            backfill.run_backfill(
                apply=True, signoff_path=wiki, wiki_path=tmp_path / "wiki.md"
            )
        )
    fetch.assert_not_awaited()
    put.assert_not_awaited()


def test_partial_signoff_aborts_with_missing_role(tmp_path):
    wiki = tmp_path / "signoff.md"
    wiki.write_text(
        "## Sign-off\n\n- PO: Approved 2026-12-18\n- Oracle: _pending_\n",
        encoding="utf-8",
    )

    assert backfill.check_signoff(wiki) == ["Oracle"]
    with (
        patch.object(backfill, "fetch_stories", AsyncMock()) as fetch,
        pytest.raises(backfill.SignoffRequiredError, match="missing sign-off: Oracle"),
    ):
        asyncio.run(
            backfill.run_backfill(
                apply=True, signoff_path=wiki, wiki_path=tmp_path / "wiki.md"
            )
        )
    fetch.assert_not_awaited()


@pytest.fixture
def http_client(monkeypatch):
    client = MagicMock(post=AsyncMock(), get=AsyncMock())
    client.__aenter__.return_value = client
    monkeypatch.setattr(backfill.httpx, "AsyncClient", MagicMock(return_value=client))
    return client


def test_fetch_stories_posts_scan_and_filters_non_dicts(http_client):
    story = {"app": "story", "id": "S-1"}
    http_client.post.return_value = httpx.Response(
        200, json={"items": [story, None, 1]}
    )

    assert asyncio.run(backfill.fetch_stories()) == [story]
    http_client.post.assert_awaited_once_with(
        f"{backfill.CLIO_URL.rstrip('/')}/vimal/scan",
        json={
            "filter_expression": "#app = :app_val",
            "expression_attr_names": {"#app": "app"},
            "expression_attr_values": {":app_val": "story"},
            "limit": 200,
        },
    )


def test_put_item_posts_item_and_returns_response_item(http_client):
    item = {"app": "story", "id": "S-1"}
    saved = {**item, "title": "Saved story"}
    http_client.post.return_value = httpx.Response(200, json={"item": saved})

    assert asyncio.run(backfill.put_item(item)) == saved
    http_client.post.assert_awaited_once_with(
        f"{backfill.CLIO_URL.rstrip('/')}/vimal/item", json=item
    )


@pytest.mark.parametrize("token", ["test-token", ""])
def test_fetch_compliance_counts_maps_counts_and_sets_bearer_header(
    http_client, monkeypatch, token
):
    monkeypatch.setattr(backfill, "HESTIA_TOKEN", token)
    http_client.get.return_value = httpx.Response(
        200, json={"missing_acceptance_criteria": 2, "unparented": 3}
    )

    assert asyncio.run(backfill.fetch_compliance_counts()) == {
        "missing_criteria": 2,
        "unparented": 3,
    }
    http_client.get.assert_awaited_once_with(
        f"{backfill.HESTIA_URL.rstrip('/')}/po/story-structure/compliance",
        headers={"Authorization": f"Bearer {token}"} if token else {},
    )


@pytest.mark.parametrize(
    ("operation", "args", "method", "message"),
    [
        (backfill.fetch_stories, (), "post", "clio scan returned 503"),
        (
            backfill.put_item,
            ({"app": "story", "id": "S-1"},),
            "post",
            "clio put item returned 503",
        ),
        (
            backfill.fetch_compliance_counts,
            (),
            "get",
            "compliance endpoint returned 503",
        ),
    ],
)
def test_http_helpers_raise_on_non_200(http_client, operation, args, method, message):
    getattr(http_client, method).return_value = httpx.Response(503)

    with pytest.raises(RuntimeError, match=message):
        asyncio.run(operation(*args))


import importlib.util as _importlib_util
import logging

_MNEMO_BACKFILL_SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"
)
_mnemo_spec = _importlib_util.spec_from_file_location(
    "mnemosyne_backfill_dry_run", _MNEMO_BACKFILL_SCRIPT
)
mnemo_backfill = _importlib_util.module_from_spec(_mnemo_spec)
_mnemo_spec.loader.exec_module(mnemo_backfill)


def _mock_count_conn(descriptions, parent_ids):
    conn = MagicMock()

    def execute(sql):
        result = MagicMock()
        if "description" in sql:
            result.fetchall.return_value = [(value,) for value in descriptions]
        elif "parent_id" in sql:
            result.fetchall.return_value = [(value,) for value in parent_ids]
        else:
            result.fetchall.return_value = []
        return result

    conn.execute.side_effect = execute
    return conn


def test_dry_run_count_helpers_with_mocked_store_connection():
    conn = _mock_count_conn(
        ["## Acceptance Criteria\n- done", "", "No criteria"], ["P", None, ""]
    )

    assert mnemo_backfill.count_stories_missing_acceptance_criteria(conn) == 2
    assert mnemo_backfill.count_unparented_stories(conn) == 2
    executed = [call.args[0] for call in conn.execute.call_args_list]
    assert executed == [
        "SELECT description FROM issues",
        "SELECT parent_id FROM issues",
    ]
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in executed)


def test_dry_run_prints_banner_and_counts_exits_zero_and_never_writes(
    monkeypatch, capsys, caplog
):
    conn = _mock_count_conn(["## Acceptance Criteria", ""], ["P", None])

    monkeypatch.setattr(mnemo_backfill, "_connect", lambda db_path=None: conn)

    with caplog.at_level(logging.INFO):
        exit_code = mnemo_backfill.main(["--db", "ignored.db"])

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "DRY RUN" in output
    assert "Stories missing acceptance criteria: 1" in output
    assert "Unparented stories: 1" in output
    assert "Stories missing acceptance criteria: 1" in "\n".join(
        record.getMessage() for record in caplog.records
    )
    conn.commit.assert_not_called()
    conn.executescript.assert_not_called()
    executed = [call.args[0] for call in conn.execute.call_args_list]
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in executed)
    assert not any(
        re.search(
            r"\b(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER|COMMIT)\b", sql, re.I
        )
        for sql in executed
    )
