"""Tests for the QA wiki namespace and business-logic store (COM-54)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import qa_wiki
from athena_client import UpstreamError


def test_qa_namespace_specs_and_summary():
    specs = qa_wiki.qa_wiki_article_specs()
    ids = [spec["id"] for spec in specs]
    assert ids == ["qa-standards", "qa-business-logic", "qa-gap-register"]
    assert tuple(ids) == qa_wiki.QA_WIKI_ARTICLE_IDS
    assert all(spec["owner"] == "quality-analyst" for spec in specs)
    assert all("qa" in spec["tags"] for spec in specs)
    assert all(spec["content"].startswith("# ") for spec in specs)

    summary = qa_wiki.qa_namespace_summary()
    assert summary == {
        "namespace": "qa",
        "owner": "quality-analyst",
        "articles": ids,
        "stores": ["qa-business-logic", "qa-gap-register"],
    }


def test_seed_qa_wiki_articles_creates_missing_articles():
    put = AsyncMock(return_value={})
    with (
        patch("qa_wiki.get_item_strict", AsyncMock(return_value=None)),
        patch("qa_wiki.put_wiki_article", put),
    ):
        result = asyncio.run(qa_wiki.seed_qa_wiki_articles())

    assert result == {
        "created": list(qa_wiki.QA_WIKI_ARTICLE_IDS),
        "updated": [],
        "skipped": [],
        "errors": [],
        "total": 3,
    }
    assert put.await_count == 3
    first_kwargs = put.await_args_list[0].kwargs
    assert first_kwargs["author"] == "quality-analyst"
    assert put.await_args_list[0].args[0] == "qa-standards"


def test_seed_qa_wiki_articles_skips_existing_unless_overwrite():
    put = AsyncMock(return_value={})
    existing = {"id": "qa-standards", "content": "custom"}
    with (
        patch(
            "qa_wiki.get_item_strict",
            AsyncMock(side_effect=[existing, None, existing]),
        ),
        patch("qa_wiki.put_wiki_article", put),
    ):
        first = asyncio.run(qa_wiki.seed_qa_wiki_articles())
    assert first["skipped"] == ["qa-standards", "qa-gap-register"]
    assert first["created"] == ["qa-business-logic"]
    assert put.await_count == 1

    put.reset_mock()
    with (
        patch("qa_wiki.get_item_strict", AsyncMock(return_value=existing)),
        patch("qa_wiki.put_wiki_article", put),
    ):
        again = asyncio.run(qa_wiki.seed_qa_wiki_articles(overwrite=True))
    assert again["updated"] == list(qa_wiki.QA_WIKI_ARTICLE_IDS)
    assert again["created"] == []
    assert put.await_count == 3


def test_seed_qa_wiki_articles_is_fail_soft_per_article():
    put = AsyncMock(return_value={})
    with (
        patch(
            "qa_wiki.get_item_strict",
            AsyncMock(side_effect=[UpstreamError("read down"), None, None]),
        ),
        patch("qa_wiki.put_wiki_article", put),
    ):
        result = asyncio.run(qa_wiki.seed_qa_wiki_articles())

    assert result["created"] == ["qa-business-logic", "qa-gap-register"]
    assert result["errors"] == [{"id": "qa-standards", "error": "read down"}]
    assert put.await_count == 2

    with (
        patch("qa_wiki.get_item_strict", AsyncMock(return_value=None)),
        patch("qa_wiki.put_wiki_article", AsyncMock(side_effect=RuntimeError("write down"))),
    ):
        failed = asyncio.run(qa_wiki.seed_qa_wiki_articles())
    assert failed["created"] == []
    assert all("write down" in err["error"] for err in failed["errors"])


def test_business_logic_doc_id_and_save():
    assert qa_wiki.business_logic_doc_id("Story Pipeline", "admin") == "admin:story-pipeline"
    assert qa_wiki.business_logic_doc_id("SEO", None) == "all:seo"
    with pytest.raises(ValueError, match="alphanumeric"):
        qa_wiki.business_logic_doc_id("---")
    with pytest.raises(ValueError, match="unknown profile"):
        qa_wiki.business_logic_doc_id("seo", "bogus")

    put = AsyncMock(return_value={})
    with (
        patch("qa_wiki.get_item", AsyncMock(return_value=None)),
        patch("qa_wiki.put_item", put),
    ):
        record = asyncio.run(
            qa_wiki.save_business_logic_doc(
                "Story Pipeline",
                {"summary": "Stories flow", "flows": ["create"]},
                profile="admin",
                source="qa_scanner",
            )
        )

    assert record["app"] == "qa-business-logic"
    assert record["id"] == "admin:story-pipeline"
    assert record["feature"] == "Story Pipeline"
    assert record["feature_slug"] == "story-pipeline"
    assert record["profile"] == "admin"
    assert record["documentation"] == {"summary": "Stories flow", "flows": ["create"]}
    args, kwargs = put.await_args
    assert args == ("qa-business-logic", "admin:story-pipeline")
    assert kwargs["feature"] == "Story Pipeline"
    assert "app" not in kwargs and "id" not in kwargs


def test_save_business_logic_doc_preserves_created_at_and_validates():
    existing = {"created_at": "2026-01-01T00:00:00+00:00"}
    put = AsyncMock(return_value={})
    with (
        patch("qa_wiki.get_item", AsyncMock(return_value=existing)),
        patch("qa_wiki.put_item", put),
    ):
        record = asyncio.run(
            qa_wiki.save_business_logic_doc("SEO", {"summary": "updated"})
        )
    assert record["created_at"] == "2026-01-01T00:00:00+00:00"
    assert record["profile"] == "all"

    with pytest.raises(ValueError, match="feature is required"):
        asyncio.run(qa_wiki.save_business_logic_doc(" ", {}))
    with pytest.raises(ValueError, match="documentation must be an object"):
        asyncio.run(qa_wiki.save_business_logic_doc("SEO", "not-a-dict"))  # type: ignore[arg-type]


def test_business_logic_get_and_list_filters():
    with patch("qa_wiki.get_item", AsyncMock(return_value={"id": "admin:seo"})):
        assert asyncio.run(
            qa_wiki.get_business_logic_doc("seo", profile="admin")
        ) == {"id": "admin:seo"}

    items = [
        {
            "id": "admin:seo",
            "feature": "SEO",
            "feature_slug": "seo",
            "profile": "admin",
            "updated_at": "2026-01-02",
        },
        {
            "id": "all:story-pipeline",
            "feature": "Story Pipeline",
            "feature_slug": "story-pipeline",
            "profile": "all",
            "updated_at": "2026-01-03",
        },
        {
            "id": "vimalmenon:blog",
            "feature": "Blog",
            "feature_slug": "blog",
            "profile": "vimalmenon",
            "updated_at": "2026-01-01",
        },
        "not-a-dict",
    ]
    with patch("qa_wiki.query_items", AsyncMock(return_value=items)):
        all_docs = asyncio.run(qa_wiki.list_business_logic_docs())
        admin_docs = asyncio.run(qa_wiki.list_business_logic_docs(profile="admin"))
        seo_docs = asyncio.run(qa_wiki.list_business_logic_docs(feature="seo"))

    assert [d["id"] for d in all_docs] == [
        "all:story-pipeline",
        "admin:seo",
        "vimalmenon:blog",
    ]
    assert [d["id"] for d in admin_docs] == ["all:story-pipeline", "admin:seo"]
    assert [d["id"] for d in seo_docs] == ["admin:seo"]


def test_gap_fingerprint_is_stable_and_normalized():
    a = qa_wiki.gap_fingerprint(
        "Story Pipeline",
        "untested edge case",
        "  Empty   response ",
        profile="admin",
        location="src/main.py:10",
    )
    b = qa_wiki.gap_fingerprint(
        "story-pipeline",
        "untested_edge_case",
        "empty response",
        profile="admin",
        location="SRC/MAIN.PY:10",
    )
    assert a == b
    with pytest.raises(ValueError, match="unknown gap category"):
        qa_wiki.gap_fingerprint("SEO", "bogus", "title")


def test_upsert_gap_creates_and_dedupes():
    put = AsyncMock(return_value={})
    with (
        patch("qa_wiki.query_items", AsyncMock(return_value=[])),
        patch("qa_wiki.put_item", put),
    ):
        gap = asyncio.run(
            qa_wiki.upsert_gap(
                feature="Story Pipeline",
                category="missing-acceptance-criteria",
                severity="high",
                title="No criteria for edge flow",
                profile="admin",
                description="detail",
                location="main.py:42",
            )
        )
    assert gap["app"] == "qa-gap-register"
    assert gap["id"].startswith("gap-")
    assert gap["status"] == "open"
    assert gap["seen_count"] == 1
    assert gap["fingerprint"] == qa_wiki.gap_fingerprint(
        "Story Pipeline",
        "missing-acceptance-criteria",
        "No criteria for edge flow",
        profile="admin",
        location="main.py:42",
    )
    put.assert_awaited_once()

    existing = {
        "app": "qa-gap-register",
        "id": gap["id"],
        "fingerprint": gap["fingerprint"],
        "status": "triaged",
        "seen_count": 2,
        "triage_note": "tracked",
        "first_seen_at": "2026-01-01T00:00:00+00:00",
    }
    put.reset_mock()
    with (
        patch("qa_wiki.query_items", AsyncMock(return_value=[existing])),
        patch("qa_wiki.put_item", put),
    ):
        refreshed = asyncio.run(
            qa_wiki.upsert_gap(
                feature="Story Pipeline",
                category="missing-acceptance-criteria",
                severity="critical",
                title="No criteria for edge flow",
                profile="admin",
                location="main.py:42",
                evidence=["log line"],
            )
        )
    assert refreshed["seen_count"] == 3
    assert refreshed["status"] == "triaged"
    assert refreshed["triage_note"] == "tracked"
    assert refreshed["severity"] == "critical"
    assert refreshed["evidence"] == ["log line"]
    assert refreshed["first_seen_at"] == "2026-01-01T00:00:00+00:00"
    put.assert_awaited_once()


def test_upsert_gap_suppresses_closed_and_supports_reopen_and_validation():
    existing = {
        "app": "qa-gap-register",
        "id": "gap-closed",
        "fingerprint": "fp",
        "status": "resolved",
        "seen_count": 1,
        "triage_note": "fixed",
    }
    put = AsyncMock(return_value={})
    with (
        patch("qa_wiki.query_items", AsyncMock(return_value=[existing])),
        patch("qa_wiki.put_item", put),
    ):
        suppressed = asyncio.run(
            qa_wiki.upsert_gap(
                feature="SEO",
                category="logic-mismatch",
                title="Mismatch",
                fingerprint="fp",
            )
        )
    assert suppressed == existing
    put.assert_not_awaited()

    with (
        patch("qa_wiki.query_items", AsyncMock(return_value=[existing])),
        patch("qa_wiki.put_item", put),
    ):
        reopened = asyncio.run(
            qa_wiki.upsert_gap(
                feature="SEO",
                category="logic-mismatch",
                title="Mismatch",
                fingerprint="fp",
                reopen=True,
            )
        )
    assert reopened["status"] == "open"
    assert reopened["reopened_at"]
    put.assert_awaited_once()

    with pytest.raises(ValueError, match="feature is required"):
        asyncio.run(qa_wiki.upsert_gap(category="logic-mismatch", title="x"))
    with pytest.raises(ValueError, match="title is required"):
        asyncio.run(qa_wiki.upsert_gap(feature="SEO", category="logic-mismatch"))
    with pytest.raises(ValueError, match="unknown gap severity"):
        asyncio.run(
            qa_wiki.upsert_gap(
                feature="SEO",
                category="logic-mismatch",
                title="x",
                severity="extreme",
            )
        )


def test_list_gaps_and_get_gap_and_status_updates():
    with patch("qa_wiki.get_item", AsyncMock(return_value={"id": "gap-1"})):
        assert asyncio.run(qa_wiki.get_gap("gap-1")) == {"id": "gap-1"}

    items = [
        {
            "id": "gap-1",
            "feature": "SEO",
            "feature_slug": "seo",
            "profile": "admin",
            "category": "logic-mismatch",
            "severity": "high",
            "status": "open",
            "updated_at": "2026-01-01",
        },
        {
            "id": "gap-2",
            "feature": "Blog",
            "feature_slug": "blog",
            "profile": "vimalmenon",
            "category": "untested-edge-case",
            "severity": "low",
            "status": "resolved",
            "updated_at": "2026-01-02",
        },
    ]
    with patch("qa_wiki.query_items", AsyncMock(return_value=items)):
        all_gaps = asyncio.run(qa_wiki.list_gaps())
        open_admin = asyncio.run(
            qa_wiki.list_gaps(status="open", profile="admin", feature="seo")
        )
        low = asyncio.run(qa_wiki.list_gaps(severity="low"))
    assert [g["id"] for g in all_gaps] == ["gap-2", "gap-1"]
    assert [g["id"] for g in open_admin] == ["gap-1"]
    assert [g["id"] for g in low] == ["gap-2"]

    put = AsyncMock(return_value={})
    with (
        patch("qa_wiki.get_item", AsyncMock(return_value={"app": "qa-gap-register", "id": "gap-1"})),
        patch("qa_wiki.put_item", put),
    ):
        updated = asyncio.run(
            qa_wiki.update_gap_status(
                "gap-1", "triaged", triage_note="needs review", triaged_by="po"
            )
        )
    assert updated["status"] == "triaged"
    assert updated["triage_note"] == "needs review"
    assert updated["triaged_by"] == "po"
    assert updated["triaged_at"]
    put.assert_awaited_once()

    with pytest.raises(ValueError, match="unknown gap status"):
        asyncio.run(qa_wiki.update_gap_status("gap-1", "bogus"))
    with (
        patch("qa_wiki.get_item", AsyncMock(return_value=None)),
        pytest.raises(UpstreamError, match="gap missing not found"),
    ):
        asyncio.run(qa_wiki.update_gap_status("missing", "resolved"))


def test_markdown_renderers_and_syncs():
    docs = [
        {
            "id": "admin:seo",
            "feature": "SEO",
            "profile": "admin",
            "source": "qa_scanner",
            "updated_at": "2026-01-01",
            "documentation": {
                "summary": "Search visibility work",
                "flows": ["audit", "suggest"],
                "rules": ["no auto publish"],
                "endpoints": ["GET /seo"],
                "routes": ["/seo"],
                "edge_cases": ["empty data"],
                "acceptance_criteria": ["AC1"],
            },
        }
    ]
    rendered = qa_wiki.render_business_logic_markdown(docs)
    assert "SEO (admin)" in rendered
    assert "Search visibility work" in rendered
    assert "- audit" in rendered
    assert "- AC1" in rendered
    assert "Flows" in rendered
    assert "No business-logic documentation recorded yet." in (
        qa_wiki.render_business_logic_markdown([])
    )

    gaps = [
        {
            "id": "gap-1",
            "feature": "SEO",
            "profile": "admin",
            "category": "logic-mismatch",
            "severity": "high",
            "title": "Mismatch",
            "status": "triaged",
            "seen_count": 2,
            "last_seen_at": "2026-01-01",
            "description": "desc",
            "location": "main.py:1",
            "triage_note": "assigned",
            "triaged_by": "po",
        }
    ]
    register = qa_wiki.render_gap_register_markdown(gaps)
    assert "Total gaps: 1" in register
    assert "[high] Mismatch" in register
    assert "Status: triaged" in register
    assert "Triage: triaged by po" in register
    assert "No gaps recorded yet." in qa_wiki.render_gap_register_markdown([])

    put = AsyncMock(return_value={"ok": True})
    with patch("qa_wiki.put_wiki_article", put):
        asyncio.run(qa_wiki.sync_qa_business_logic_article(docs))
        asyncio.run(qa_wiki.sync_qa_gap_register_article(gaps))
    assert put.await_count == 2
    assert put.await_args_list[0].args[0] == "qa-business-logic"
    assert put.await_args_list[1].args[0] == "qa-gap-register"
    assert put.await_args_list[0].kwargs["author"] == "quality-analyst"

    with (
        patch("qa_wiki.list_business_logic_docs", AsyncMock(return_value=docs)),
        patch("qa_wiki.list_gaps", AsyncMock(return_value=gaps)),
        patch("qa_wiki.put_wiki_article", AsyncMock(return_value={"ok": True})) as put2,
    ):
        asyncio.run(qa_wiki.sync_qa_business_logic_article())
        asyncio.run(qa_wiki.sync_qa_gap_register_article())
    assert put2.await_count == 2


def test_new_gap_id():
    gap_id = qa_wiki.new_gap_id()
    assert gap_id.startswith("gap-")
    assert len(gap_id) == 16
