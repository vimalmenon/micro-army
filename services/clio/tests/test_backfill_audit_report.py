import asyncio
from unittest.mock import AsyncMock, patch

import backfill_story_structure as backfill


def _approved_signoff(tmp_path):
    path = tmp_path / "story-structure.md"
    path.write_text(
        "## Sign-off\n\n- PO: Elara — Approved 2026-12-18\n"
        "- Oracle: Approved 2026-12-18\n",
        encoding="utf-8",
    )
    return path


def _stories():
    return [
        {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Main story without criteria",
            "acceptance_criteria": "",
            "parent": "TOP",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Orphan story",
            "acceptance_criteria": "Done",
            "parent": None,
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    ]


def test_dry_run_appends_before_counts_to_wiki_audit_report(tmp_path):
    wiki = tmp_path / "story-structure.md"
    wiki.write_text("# Story structure\n", encoding="utf-8")
    put_item = AsyncMock()

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=_stories())),
        patch.object(backfill, "put_item", new=put_item),
    ):
        result = asyncio.run(backfill.run_backfill(apply=False, wiki_path=wiki))

    put_item.assert_not_awaited()
    assert result["writes"] == 0
    text = wiki.read_text(encoding="utf-8")
    assert "## Backfill audit report" in text
    assert "| Metric | Before (dry-run) | After (apply) |" in text
    assert "| Missing acceptance criteria | 1 | — |" in text
    assert "| Unparented stories | 1 | — |" in text


def test_apply_appends_after_counts_from_compliance_endpoint_side_by_side(tmp_path):
    wiki = tmp_path / "story-structure.md"
    wiki.write_text("# Story structure\n", encoding="utf-8")
    compliance = AsyncMock(return_value={"missing_criteria": 0, "unparented": 0})
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=_stories())),
        patch.object(backfill, "put_item", new=put_item),
        patch.object(backfill, "fetch_compliance_counts", new=compliance),
    ):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=wiki,
            )
        )

    assert result["writes"] > 0
    compliance.assert_awaited_once()
    text = wiki.read_text(encoding="utf-8")
    assert "| Metric | Before (dry-run) | After (apply) |" in text
    assert "| Missing acceptance criteria | 1 | 0 |" in text
    assert "| Unparented stories | 1 | 0 |" in text


def test_apply_preserves_existing_before_row_when_updating_after(tmp_path):
    wiki = tmp_path / "story-structure.md"
    wiki.write_text("# Story structure\n", encoding="utf-8")

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=_stories())),
        patch.object(backfill, "put_item", new=AsyncMock()),
        patch.object(
            backfill, "fetch_compliance_counts", new=AsyncMock(return_value={})
        ),
    ):
        asyncio.run(backfill.run_backfill(apply=False, wiki_path=wiki))

    assert "| Missing acceptance criteria | 1 | — |" in wiki.read_text(encoding="utf-8")

    with (
        patch.object(backfill, "fetch_stories", new=AsyncMock(return_value=_stories())),
        patch.object(backfill, "put_item", new=AsyncMock()),
        patch.object(
            backfill,
            "fetch_compliance_counts",
            new=AsyncMock(return_value={"missing_criteria": 0, "unparented": 1}),
        ),
    ):
        asyncio.run(
            backfill.run_backfill(
                apply=True,
                signoff_path=_approved_signoff(tmp_path),
                wiki_path=wiki,
            )
        )

    text = wiki.read_text(encoding="utf-8")
    assert text.count("## Backfill audit report") == 1
    assert "| Missing acceptance criteria | 1 | 0 |" in text
    assert "| Unparented stories | 1 | 1 |" in text


def test_fetch_compliance_counts_maps_hestia_response():
    class Response:
        status_code = 200

        def json(self):
            return {"missing_acceptance_criteria": 3, "unparented": 2, "total": 5}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers):
            assert url.endswith("/po/story-structure/compliance")
            return Response()

    with patch.object(backfill.httpx, "AsyncClient", return_value=FakeClient()):
        result = asyncio.run(backfill.fetch_compliance_counts())

    assert result == {"missing_criteria": 3, "unparented": 2}
