import asyncio
import inspect
import json
import logging
import re
import sys
from copy import deepcopy
from datetime import datetime
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import backfill_story_structure as backfill
import httpx
import pytest
from backfill_story_structure import PLACEHOLDER, WRAPPER_ID, build_story_record


def test_dry_run_makes_zero_put_item_calls_and_prints_before_counts(capsys, tmp_path):
    stories = [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Missing criteria",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
        },
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Has criteria and parent",
            "acceptance_criteria": "Given/When/Then",
            "parent": "MAIN-1",
        },
        {
            "app": "story",
            "id": "S-3",
            "identifier": "S-3",
            "title": "Orphan",
            "acceptance_criteria": "Done",
            "parent": None,
        },
    ]
    put_item = AsyncMock()

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(
            backfill.run_backfill(apply=False, wiki_path=tmp_path / "wiki.md")
        )

    put_item.assert_not_awaited()
    output = capsys.readouterr().out
    assert "Missing acceptance criteria: 1" in output
    assert "Unparented stories: 1" in output
    assert result["writes"] == 0
    assert result["placeholders"] == 0
    assert result["wrappers"] == 0


def _approved_signoff(tmp_path):
    path = tmp_path / "story-structure.md"
    path.write_text(
        "## Sign-off\n\n- PO: Elara — Approved 2026-12-18\n"
        "- Oracle: Approved 2026-12-18\n",
        encoding="utf-8",
    )
    return path


def test_apply_mode_adds_acceptance_criteria_placeholders(tmp_path):
    created_at = "2026-01-01T00:00:00+00:00"
    stories = [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Main story without criteria",
            "acceptance_criteria": "",
            "parent": "TOP",
            "created_at": created_at,
        }
    ]
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert result["placeholders"] == 1
    assert result["writes"] == 1
    put_item.assert_awaited_once()
    written = put_item.await_args.args[0]
    assert written["app"] == "story"
    assert written["id"] == "S-1"
    assert written["acceptance_criteria"] == backfill.PLACEHOLDER
    assert written["created_at"] == created_at
    assert written["updated_at"].endswith("+00:00")


def test_apply_mode_creates_main_story_wrappers_for_orphans(caplog, tmp_path):
    stories = [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Orphan story",
            "acceptance_criteria": "Done",
            "parent": None,
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    ]
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert result["wrappers"] == 1
    assert result["linked_orphans"] == 1
    assert result["writes"] == 2
    assert any(
        record.levelno == logging.INFO
        and "created main-story wrapper" in record.getMessage()
        for record in caplog.records
    )
    written_items = [call.args[0] for call in put_item.await_args_list]
    wrapper = next(item for item in written_items if item.get("main_story"))
    assert wrapper["app"] == "story"
    assert wrapper["id"] == backfill.WRAPPER_ID
    assert wrapper["acceptance_criteria"] == backfill.PLACEHOLDER
    assert wrapper["updated_at"].endswith("+00:00")
    orphan_update = next(item for item in written_items if not item.get("main_story"))
    assert orphan_update["parent"] == backfill.WRAPPER_ID
    assert orphan_update["acceptance_criteria"] == "Done"


def test_apply_links_orphan_that_already_has_criteria_and_null_parent(caplog, tmp_path):
    stories = [
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "acceptance_criteria": "Done",
            "parent": None,
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
    ]
    snapshot = deepcopy(stories)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert result["writes"] == 2
    assert result["linked_orphans"] == result["wrappers"] == 1
    assert result["failures"] == result["placeholders"] == 0
    wrapper, orphan = [call.args[0] for call in put_item.await_args_list]
    assert wrapper["id"] == backfill.WRAPPER_ID
    assert wrapper["main_story"] is True
    assert orphan["id"] == "S-2"
    assert orphan["parent"] == backfill.WRAPPER_ID
    assert orphan["acceptance_criteria"] == "Done"
    assert stories == snapshot
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


def test_second_apply_run_performs_zero_put_item_calls_and_prints_zero_writes(
    capsys, tmp_path
):
    store = {
        "S-1": {"id": "S-1", "acceptance_criteria": "", "parent": "MAIN-1"},
        "S-2": {"id": "S-2", "acceptance_criteria": "", "parent": None},
    }

    async def fetch():
        return deepcopy(list(store.values()))

    async def put(item):
        store[item["id"]] = deepcopy(item)
        return item

    put_item = AsyncMock(side_effect=put)
    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(side_effect=fetch)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
    ):
        first = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )
        calls_after_first = put_item.await_count
        assert calls_after_first == first["writes"] == 4
        orphan_placeholder = put_item.await_args_list[1].args[0]
        assert orphan_placeholder["id"] == "S-2"
        assert orphan_placeholder["acceptance_criteria"] == backfill.PLACEHOLDER
        assert orphan_placeholder["parent"] is None
        snapshot = deepcopy(store)
        capsys.readouterr()

        second = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert put_item.await_count == calls_after_first
    assert second["writes"] == 0
    assert second["placeholders"] == 0
    assert second["wrappers"] == 0
    assert second["linked_orphans"] == 0
    assert "Wrote 0 items" in capsys.readouterr().out
    assert store == snapshot


def test_put_item_failure_logs_error_continues_remaining_and_preserves_input_records(
    caplog, tmp_path
):
    stories = [
        {"identifier": story_id, "acceptance_criteria": "", "parent": "MAIN-1"}
        for story_id in ("S-1", "S-2")
    ]
    snapshot = deepcopy(stories)
    store = {story["identifier"]: deepcopy(story) for story in stories}

    async def put(item):
        if item["id"] == "S-1":
            raise RuntimeError("clio unavailable")
        store[item["id"]] = deepcopy(item)
        return item

    put_item = AsyncMock(side_effect=put)
    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert put_item.await_count == 2
    assert result["placeholders"] == result["writes"] == 1
    assert result["failures"] == 1
    assert caplog.record_tuples == [
        (
            backfill.__name__,
            logging.ERROR,
            "failed to add acceptance criteria placeholder to S-1: clio unavailable",
        )
    ]
    assert stories == snapshot
    assert store["S-1"] == snapshot[0]
    assert store["S-2"]["acceptance_criteria"] == backfill.PLACEHOLDER
    assert store["S-2"]["app"] == "story"
    assert store["S-2"]["id"] == "S-2"


def test_fetch_failure_logs_error_and_raises(caplog, tmp_path):
    fetch = AsyncMock(side_effect=RuntimeError("clio scan returned 503"))
    put_item = AsyncMock()
    with (
        patch.object(backfill, "fetch_stories", new=fetch),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
        pytest.raises(RuntimeError, match="clio scan returned 503"),
    ):
        asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    put_item.assert_not_awaited()
    assert caplog.record_tuples == [
        (
            backfill.__name__,
            logging.ERROR,
            "failed to fetch stories from Clio: clio scan returned 503",
        )
    ]


def test_wrapper_creation_failure_logs_and_does_not_link_orphans(caplog, tmp_path):
    orphan = {"id": "S-1", "acceptance_criteria": "Done", "parent": None}
    snapshot = deepcopy(orphan)
    put_item = AsyncMock(side_effect=RuntimeError("clio down"))
    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=[orphan])),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    put_item.assert_awaited_once()
    assert put_item.await_args.args[0]["id"] == backfill.WRAPPER_ID
    assert result["wrappers"] == result["linked_orphans"] == result["writes"] == 0
    assert result["failures"] == 1
    assert caplog.record_tuples == [
        (
            backfill.__name__,
            logging.ERROR,
            f"failed to create main-story wrapper {backfill.WRAPPER_ID}: clio down",
        )
    ]
    assert orphan == snapshot


def test_orphan_link_failure_logs_and_continues(caplog, tmp_path):
    stories = [
        {"id": "MAIN-1", "main_story": True},
        {"id": "S-1", "acceptance_criteria": "Done", "parent": None},
        {"id": "S-2", "acceptance_criteria": "Done", "parent": None},
    ]
    snapshot = deepcopy(stories)
    put_item = AsyncMock(side_effect=[RuntimeError("link down"), {"ok": True}])
    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert put_item.await_count == 2
    assert result["linked_orphans"] == result["writes"] == 1
    assert result["failures"] == 1
    written = put_item.await_args.args[0]
    assert written["id"] == "S-2"
    assert written["parent"] == "MAIN-1"
    assert caplog.record_tuples == [
        (
            backfill.__name__,
            logging.ERROR,
            "failed to link orphan S-1 to wrapper MAIN-1: link down",
        )
    ]
    assert stories == snapshot


@pytest.fixture
def clio_http(monkeypatch):
    requests = []
    responses = []

    def respond(request):
        requests.append(request)
        return responses.pop(0)

    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(respond))
    monkeypatch.setattr(backfill.httpx, "AsyncClient", client)
    return requests, responses


def test_fetch_stories_posts_scan_and_returns_items(clio_http):
    requests, responses = clio_http
    responses.extend(
        [
            httpx.Response(200, json={"items": [{"id": "S-1"}, "bad", {"id": "S-2"}]}),
            httpx.Response(503),
        ]
    )

    assert asyncio.run(backfill.fetch_stories()) == [{"id": "S-1"}, {"id": "S-2"}]
    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/vimal/scan"
    payload = json.loads(request.content)
    assert payload["filter_expression"] == "#app = :app_val"
    assert payload["expression_attr_names"] == {"#app": "app"}
    assert payload["expression_attr_values"] == {":app_val": "story"}

    with pytest.raises(RuntimeError, match="clio scan returned 503"):
        asyncio.run(backfill.fetch_stories())


def test_put_item_posts_item_and_handles_error(clio_http):
    requests, responses = clio_http
    item = {"app": "story", "id": "S-1"}
    saved = {**item, "saved": True}
    responses.extend([httpx.Response(200, json={"item": saved}), httpx.Response(503)])

    assert asyncio.run(backfill.put_item(item)) == saved
    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/vimal/item"
    assert json.loads(request.content) == item

    with pytest.raises(RuntimeError, match="clio put item returned 503"):
        asyncio.run(backfill.put_item(item))


@pytest.mark.parametrize(("flags", "apply"), [([], False), (["--apply"], True)])
def test_main_parses_apply_flag(monkeypatch, flags, apply):
    monkeypatch.setattr(sys, "argv", ["prog", *flags])
    run_backfill = AsyncMock()
    monkeypatch.setattr(backfill, "run_backfill", run_backfill)

    assert backfill.main() == 0
    run_backfill.assert_awaited_once_with(apply=apply)


def test_per_record_failures_increment_counter_and_continue_loop(caplog, tmp_path):
    stories = [
        {"id": f"S-{index}", "acceptance_criteria": "", "parent": "MAIN-1"}
        for index in (1, 2, 3)
    ]

    async def put(item):
        if item["id"] in {"S-1", "S-2"}:
            raise RuntimeError(f"clio down for {item['id']}")
        return item

    put_item = AsyncMock(side_effect=put)
    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert put_item.await_count == 3
    assert result["failures"] == 2
    assert result["placeholders"] == result["writes"] == 1
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "S-1" in message and "clio down for S-1" in message for message in messages
    )
    assert any(
        "S-2" in message and "clio down for S-2" in message for message in messages
    )


def test_build_story_record_has_annotated_return_docstring_and_validates_fields():
    builder = backfill.build_story_record
    assert inspect.signature(builder).return_annotation is not inspect.Signature.empty
    assert builder.__doc__
    story = {
        "id": "S-1",
        "identifier": "S-1",
        "app": "story",
        "acceptance_criteria": "Done",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    snapshot = deepcopy(story)
    now = "2026-12-18T12:00:00+00:00"

    item = builder(
        story, now=now, acceptance_criteria=backfill.PLACEHOLDER, parent="MAIN-1"
    )

    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in item)
    assert item["acceptance_criteria"] == backfill.PLACEHOLDER
    assert item["parent"] == "MAIN-1"
    assert item["updated_at"] == now
    assert item["created_at"] == snapshot["created_at"]
    assert story == snapshot


@pytest.fixture
def started_story():
    return {
        "id": "S-1",
        "acceptance_criteria": "Done",
        "parent": None,
        "started_at": "2026-01-01T09:30:00.123+05:30",
    }


@pytest.mark.parametrize(
    "overrides",
    [{"acceptance_criteria": PLACEHOLDER}, {"parent": WRAPPER_ID}],
    ids=["placeholder", "parent-relink"],
)
def test_build_story_record_preserves_started_at(started_story, overrides):
    started_at = started_story["started_at"]
    now = "2026-12-18T12:00:00Z"

    record = build_story_record(started_story, now=now, **overrides)

    assert record["started_at"] == started_at
    assert record["updated_at"] == now
    assert {field: record[field] for field in overrides} == overrides


def test_build_story_record_preserves_started_at_across_both_steps(started_story):
    started_story["acceptance_criteria"] = ""
    started_at = started_story["started_at"]
    now = "2026-12-18T12:00:00Z"

    placeholder = build_story_record(
        started_story, now=now, acceptance_criteria=PLACEHOLDER
    )
    relinked = build_story_record(placeholder, now=now, parent=WRAPPER_ID)

    assert relinked["acceptance_criteria"] == PLACEHOLDER
    assert relinked["parent"] == WRAPPER_ID
    assert relinked["started_at"] == placeholder["started_at"] == started_at
    assert started_story["started_at"] == started_at


def test_build_story_record_preserves_null_started_at():
    record = build_story_record(
        {"id": "S-1", "started_at": None},
        now="2026-12-18T12:00:00Z",
        acceptance_criteria=PLACEHOLDER,
        parent=WRAPPER_ID,
    )

    assert record["started_at"] is None


def test_build_story_record_preserves_null_parent_for_unparented_source():
    story = {
        "app": "story",
        "id": "S-2",
        "identifier": "S-2",
        "acceptance_criteria": "Done",
        "parent": None,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    snapshot = deepcopy(story)
    now = "2026-12-18T12:00:00+00:00"

    record = backfill.build_story_record(story, now=now)

    assert record["parent"] is None
    assert backfill.build_story_record({**story, "parent": ""}, now=now)["parent"] == ""
    with pytest.raises(ValueError, match="parent must be a string or null"):
        backfill.build_story_record({**story, "parent": 123}, now=now)
    with pytest.raises(ValueError, match="parent must be a non-empty string"):
        backfill.build_story_record(story, now=now, parent="  ")
    assert story == snapshot


def test_build_wrapper_record_has_annotated_return_docstring_and_iso_timestamps():
    builder = backfill.build_wrapper_record
    assert inspect.signature(builder).return_annotation is not inspect.Signature.empty
    assert builder.__doc__
    now = "2026-12-18T12:00:00+00:00"

    item = builder(now=now)

    assert item["app"] == "story"
    assert item["id"] == item["identifier"] == backfill.WRAPPER_ID
    assert item["main_story"] is True
    assert item["acceptance_criteria"] == backfill.PLACEHOLDER
    assert item["created_at"] == item["updated_at"] == now
    assert datetime.fromisoformat(item["created_at"]) == datetime.fromisoformat(
        item["updated_at"]
    )
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in item)


@pytest.mark.parametrize(
    ("story", "now", "error"),
    [
        (
            {
                "app": "story",
                "id": "S-1",
                "acceptance_criteria": "Done",
                "created_at": "not-a-date",
            },
            None,
            "created_at",
        ),
        (
            {"app": "story", "id": "S-1", "acceptanceCriteria": "Done"},
            None,
            "field acceptanceCriteria must be snake_case",
        ),
        ({"app": "story", "acceptance_criteria": "Done"}, None, "id"),
        ({"app": "story", "id": "S-1"}, "not-iso", "updated_at"),
        ({"id": "S-1", "acceptance_criteria": ""}, None, "acceptance_criteria"),
        (
            {"id": "S-1", "acceptance_criteria": [None, " "]},
            None,
            "acceptance_criteria",
        ),
        ({"id": "S-1", "main_story": 1}, None, "main_story"),
    ],
)
def test_build_story_record_rejects_invalid_records(story, now, error):
    snapshot = deepcopy(story)

    with pytest.raises(ValueError, match=error):
        backfill.build_story_record(story, now=now)

    assert story == snapshot


def test_apply_skips_put_item_when_record_construction_fails(caplog, tmp_path):
    stories = [
        {
            "id": "S-1",
            "identifier": "S-1",
            "app": "story",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
    ]
    snapshot = deepcopy(stories)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill, "build_story_record", side_effect=ValueError("bad record fields")
        ),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        caplog.at_level(logging.ERROR, logger=backfill.__name__),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    put_item.assert_not_awaited()
    assert result["writes"] == result["placeholders"] == 0
    assert result["failures"] == 1
    assert caplog.record_tuples == [
        (
            backfill.__name__,
            logging.ERROR,
            "failed to build backfill record for S-1: bad record fields",
        )
    ]
    assert stories == snapshot


def test_apply_constructs_and_validates_all_records_before_put_item(tmp_path):
    timestamp = "2026-01-01T00:00:00+00:00"
    stories = [
        {
            "id": story_id,
            "acceptance_criteria": criteria,
            "parent": parent,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        for story_id, criteria, parent in (
            ("S-1", "", "MAIN-1"),
            ("S-2", "Done", None),
        )
    ]
    snapshot = deepcopy(stories)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert put_item.await_count == result["writes"] == 3
    assert result["failures"] == 0
    written = {call.args[0]["id"]: call.args[0] for call in put_item.await_args_list}
    for item in written.values():
        assert all(re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in item)
        datetime.fromisoformat(item["created_at"])
        datetime.fromisoformat(item["updated_at"])
    assert written["S-1"]["acceptance_criteria"] == backfill.PLACEHOLDER
    assert written["S-2"]["parent"] == backfill.WRAPPER_ID
    wrapper = written[backfill.WRAPPER_ID]
    assert wrapper["created_at"] == wrapper["updated_at"]
    assert stories == snapshot


def test_cli_dry_run_exits_zero_prints_main_and_orphan_counts_and_no_writes(
    capsys, tmp_path
):
    stories = [
        {"id": "S-1", "acceptance_criteria": "", "parent": "MAIN-1"},
        {"id": "S-2", "acceptance_criteria": "Done", "parent": "MAIN-1"},
        {"id": "S-3", "acceptance_criteria": "Done", "parent": None},
    ]
    put_item = AsyncMock()

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(backfill, "update_audit_report", new=MagicMock()),
        patch.object(backfill, "SIGNOFF_PATH", new=tmp_path / "wiki.md"),
    ):
        exit_code = backfill.main([])

    assert exit_code == 0
    out = capsys.readouterr().out.splitlines()
    assert "Missing acceptance criteria: 1" in out
    assert "Unparented stories: 1" in out
    put_item.assert_not_called()
    put_item.assert_not_awaited()


@pytest.mark.parametrize("writes", [0, 3])
def test_run_pipeline_returns_write_counter_from_run_backfill(writes):
    run_backfill = AsyncMock(return_value={"writes": writes, "failures": 0})
    with patch.object(backfill, "run_backfill", new=run_backfill):
        result = asyncio.run(
            backfill.run_pipeline(apply=True, signoff_path="s", wiki_path="w")
        )

    assert result == writes
    run_backfill.assert_awaited_once_with(apply=True, signoff_path="s", wiki_path="w")


def test_cli_apply_zero_change_run_prints_zero_changes(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "SIGNOFF_PATH", _approved_signoff(tmp_path))
    stories = [
        {
            "id": "S-1",
            "identifier": "S-1",
            "app": "story",
            "acceptance_criteria": "Done",
            "parent": "MAIN-1",
        }
    ]
    put_item = AsyncMock()

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        patch.object(backfill, "update_audit_report", new=MagicMock()),
    ):
        assert backfill.main(["--apply"]) == 0

    out = capsys.readouterr().out
    assert "Applied 0 changes" in out
    assert "Wrote 0 items" in out
    put_item.assert_not_awaited()


def test_cli_apply_n_change_run_prints_n_changes(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "SIGNOFF_PATH", _approved_signoff(tmp_path))
    stories = [
        {
            "id": story_id,
            "identifier": story_id,
            "app": "story",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
        }
        for story_id in ("S-1", "S-2")
    ]
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 0}),
        ),
        patch.object(backfill, "update_audit_report", new=MagicMock()),
    ):
        assert backfill.main(["--apply"]) == 0

    out = capsys.readouterr().out
    assert "Applied 2 changes" in out
    assert "Wrote 2 items" in out
    assert put_item.await_count == 2


def test_apply_mode_creates_no_wrapper_when_no_orphans_detected(tmp_path):
    stories = [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Properly parented story",
            "acceptance_criteria": "Given/When/Then",
            "parent": "MAIN-1",
        }
    ]
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=stories)),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=tmp_path / "wiki.md",
            )
        )

    assert result["orphans"] == 0
    assert result["wrappers"] == 0
    assert result["linked_orphans"] == 0
    assert result["writes"] == 0
    put_item.assert_not_awaited()


def test_resolve_story_structure_wiki_repo_layout_uses_repo_root():
    path = backfill._resolve_story_structure_wiki(
        env_path="",
        module_file=Path("/repo/services/clio/src/backfill_story_structure.py"),
    )
    assert path == Path("/repo/wiki/story-structure.md")


def test_resolve_story_structure_wiki_container_layout_has_few_parents():
    module = Path("/app/src/backfill_story_structure.py")
    assert len(module.parents) == 3
    path = backfill._resolve_story_structure_wiki(env_path="", module_file=module)
    assert path == Path("/app/wiki/story-structure.md")
    assert path.is_file() is False


def test_resolve_story_structure_wiki_container_layout_not_index_error():
    path = backfill._resolve_story_structure_wiki(
        env_path="", module_file=Path("/app/src/backfill_story_structure.py")
    )
    assert path.name == "story-structure.md"
    assert path.parent.name == "wiki"


def test_resolve_story_structure_wiki_env_override_wins(monkeypatch, tmp_path):
    target = tmp_path / "custom-wiki.md"
    monkeypatch.setenv("STORY_STRUCTURE_WIKI", str(target))
    path = backfill._resolve_story_structure_wiki(
        module_file=Path("/app/src/backfill_story_structure.py")
    )
    assert path == target


def test_check_signoff_absent_default_wiki_reports_missing_roles_without_error(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("STORY_STRUCTURE_WIKI", str(tmp_path / "missing-wiki.md"))
    path = backfill._resolve_story_structure_wiki(
        module_file=Path("/app/src/backfill_story_structure.py")
    )
    assert path.is_file() is False
    assert backfill.check_signoff(path) == ["PO", "Oracle"]
