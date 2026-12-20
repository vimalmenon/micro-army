"""Tests for the profile-label backfill script (dry-run, apply, idempotency)."""

import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_profile_labels.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_backfill_profile_labels", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_script()


class FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload or {}
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"{self.status_code}",
                request=httpx.Request("GET", "http://x"),
                response=None,
            )


def _client(pages, posted=None):
    client = AsyncMock()

    async def get(url, params=None, headers=None):
        offset = (params or {}).get("offset", 0) // backfill.PAGE_SIZE
        page = pages[offset] if offset < len(pages) else []
        return FakeResponse(
            {"items": page, "next_cursor": "next" if offset + 1 < len(pages) else None}
        )

    async def post(url, json=None, headers=None):
        if posted is not None:
            posted.append((url, json))
        return FakeResponse({})

    client.get = AsyncMock(side_effect=get)
    client.post = AsyncMock(side_effect=post)
    return client


def test_dry_run_counts_unlabelled_issues_and_writes_nothing():
    pages = [
        [
            {"identifier": "COM-1", "labels": []},
            {"identifier": "COM-2", "labels": ["profile:admin"]},
        ]
    ]
    client = _client(pages, posted=[])
    result = asyncio.run(backfill.run_backfill(apply_writes=False, client=client))
    assert result == {"total": 2, "missing": 1, "writes": 0}
    assert client.post.await_count == 0


def test_apply_adds_profile_admin_to_each_unlabelled_issue():
    pages = [
        [
            {"identifier": "COM-1", "labels": ["Backend"]},
            {"identifier": "COM-2", "labels": []},
        ]
    ]
    posted = []
    client = _client(pages, posted=posted)
    result = asyncio.run(backfill.run_backfill(apply_writes=True, client=client))
    assert result == {"total": 2, "missing": 2, "writes": 2}
    assert [body for _, body in posted] == [
        {"label": "profile:admin"},
        {"label": "profile:admin"},
    ]
    assert all(
        url.endswith("/api/v1/issues/COM-1/labels") or url.endswith("/COM-2/labels")
        for url, _ in posted
    )


def test_re_run_is_a_no_op_once_labels_exist():
    pages = [[{"identifier": "COM-1", "labels": ["profile:admin"]}]]
    posted = []
    client = _client(pages, posted=posted)
    result = asyncio.run(backfill.run_backfill(apply_writes=True, client=client))
    assert result == {"total": 1, "missing": 0, "writes": 0}
    assert posted == []


def test_issues_missing_profile_only_counts_issues_without_a_profile_label():
    items = [
        {"identifier": "COM-1", "labels": []},
        {"identifier": "COM-2", "labels": ["agent:mac4"]},
        {"identifier": "COM-3", "labels": ["profile:vimalmenon"]},
    ]
    assert [i["identifier"] for i in backfill.issues_missing_profile(items)] == [
        "COM-1",
        "COM-2",
    ]


def test_unknown_profile_is_rejected_before_any_write():
    client = _client([[{"identifier": "COM-1", "labels": []}]], posted=[])
    with pytest.raises(ValueError):
        asyncio.run(
            backfill.run_backfill(apply_writes=True, client=client, profile="mobile")
        )
    assert client.post.await_count == 0


def test_second_apply_run_reports_zero_updates_and_leaves_rows_unchanged():
    items = [
        {"identifier": "COM-1", "labels": ["Backend"]},
        {"identifier": "COM-2", "labels": []},
        {"identifier": "COM-3", "labels": ["profile:vimalmenon"]},
    ]
    posted = []

    client = AsyncMock()

    async def get(url, params=None, headers=None):
        snapshot = [
            {"identifier": item["identifier"], "labels": list(item["labels"])}
            for item in items
        ]
        return FakeResponse({"items": snapshot, "next_cursor": None})

    async def post(url, json=None, headers=None):
        posted.append((url, json))
        identifier = url.split("/issues/")[1].split("/labels")[0]
        for item in items:
            if item["identifier"] == identifier and json["label"] not in item["labels"]:
                item["labels"].append(json["label"])
        return FakeResponse({})

    client.get = AsyncMock(side_effect=get)
    client.post = AsyncMock(side_effect=post)

    first = asyncio.run(backfill.run_backfill(apply_writes=True, client=client))
    assert first == {"total": 3, "missing": 2, "writes": 2}
    rows_after_first = [list(item["labels"]) for item in items]
    assert rows_after_first == [
        ["Backend", "profile:admin"],
        ["profile:admin"],
        ["profile:vimalmenon"],
    ]
    post_count = client.post.await_count

    second = asyncio.run(backfill.run_backfill(apply_writes=True, client=client))
    assert second == {"total": 3, "missing": 0, "writes": 0}
    assert client.post.await_count == post_count
    assert [list(item["labels"]) for item in items] == rows_after_first
    assert len(posted) == 2


def test_list_issues_paginates_until_no_next_cursor():
    client = AsyncMock()

    async def get(url, params=None, headers=None):
        offset = (params or {}).get("offset", 0)
        if offset == 0:
            return FakeResponse(
                {
                    "items": [{"identifier": "COM-1", "labels": []}],
                    "next_cursor": "next",
                }
            )
        return FakeResponse(
            {
                "items": [{"identifier": "COM-2", "labels": ["profile:admin"]}],
                "next_cursor": None,
            }
        )

    client.get = AsyncMock(side_effect=get)
    items = asyncio.run(backfill.list_issues(client))
    assert [item["identifier"] for item in items] == ["COM-1", "COM-2"]
    offsets = [call.kwargs["params"]["offset"] for call in client.get.await_args_list]
    assert offsets == [0, 1]


@pytest.mark.parametrize(
    ("issue", "expected"),
    [
        ({"labels": ["profile:admin"]}, "skip"),
        ({"labels": ["Backend", "profile:vimalmenon"]}, "skip"),
        ({"labels": []}, "update"),
        ({"labels": ["agent:mac4"]}, "update"),
        ({"labels": "profile:admin"}, "update"),
        ("not-a-dict", "update"),
    ],
)
def test_classify_issue_skips_existing_profile_label(issue, expected):
    assert backfill.classify_issue(issue) == expected
