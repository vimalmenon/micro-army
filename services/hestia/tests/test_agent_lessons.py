import asyncio
from copy import deepcopy
from datetime import datetime
from unittest.mock import AsyncMock

import agent_lessons as store
import code_analysis
import httpx
import po
import pytest
from athena_client import UpstreamError

KEY = ("agent-lessons", "oracle")


@pytest.fixture
def documents(monkeypatch):
    items = {}

    async def get_item(app, id_):
        return deepcopy(items.get((app, id_)))

    async def put_item(app, id_, **fields):
        items[app, id_] = deepcopy({"app": app, "id": id_, **fields})

    monkeypatch.setattr(store, "get_item", get_item)
    monkeypatch.setattr(store, "put_item", put_item)
    return items


def test_round_trip_and_retirement(documents):
    async def run():
        first = await store.add_lesson(
            " oracle ", " Show tradeoffs. ", source_outcome_id=" outcome-1 "
        )
        second = await store.add_lesson("oracle", "Cite sources", provenance=" notes ")
        assert first == {
            "id": first["id"],
            "agent_id": "oracle",
            "text": "Show tradeoffs.",
            "source_outcome_id": "outcome-1",
            "evidence": "",
            "provenance": {"source_outcome_id": "outcome-1", "evidence": ""},
            "created_at": first["created_at"],
            "hit_count": 0,
            "status": "active",
            "retired_at": None,
        }
        assert len(first["id"]) == 12 and int(first["id"], 16) >= 0
        assert (
            datetime.fromisoformat(first["created_at"]).utcoffset().total_seconds() == 0
        )
        assert second["provenance"] == {"source_outcome_id": "", "evidence": "notes"}
        assert documents[KEY] == {
            "app": KEY[0],
            "id": KEY[1],
            "agent_id": "oracle",
            "lessons": [first, second],
            "updated_at": second["created_at"],
        }
        assert await store.list_lessons("oracle", "active") == [second, first]
        assert await store.list_lessons("other-agent") == []

        retired = await store.retire_lesson(" oracle ", f" {second['id']} ")
        assert retired["status"] == "retired"
        assert documents[KEY]["updated_at"] == retired["retired_at"]
        assert datetime.fromisoformat(retired["retired_at"]) >= datetime.fromisoformat(
            second["created_at"]
        )
        assert await store.retire_lesson("oracle", second["id"]) == retired
        assert await store.list_lessons("oracle") == [retired, first]
        assert await store.list_lessons("oracle", "retired") == [retired]
        assert await store.lessons_for_agent("oracle") == [first]
        with pytest.raises(
            store.AgentLessonNotFoundError, match="lesson missing not found"
        ):
            await store.retire_lesson("oracle", "missing")

    asyncio.run(run())


def test_explicit_provenance_overrides_nested(documents):
    lesson = asyncio.run(
        store.add_lesson(
            "oracle",
            "Compare alternatives",
            source_outcome_id=" explicit ",
            evidence=" evidence ",
            provenance={"source_outcome_id": "nested", "evidence": "ignored"},
        )
    )
    assert lesson["provenance"] == {
        "source_outcome_id": "explicit",
        "evidence": "evidence",
    }


@pytest.mark.parametrize(
    ("method", "args", "kwargs", "message"),
    [
        (store.add_lesson, (" ", "text"), {}, "agent_id is required"),
        (store.add_lesson, ("oracle", " "), {}, "lesson text is required"),
        (
            store.add_lesson,
            ("oracle", "text"),
            {"provenance": " "},
            "provenance is required",
        ),
        (store.list_lessons, ("oracle", "unknown"), {}, "invalid lesson status"),
        (store.retire_lesson, ("oracle", " "), {}, "lesson_id is required"),
        (store.lessons_for_agent, ("oracle", True), {}, "limit must be an integer"),
        (store.lessons_for_agent, ("oracle", 2.5), {}, "limit must be an integer"),
    ],
)
def test_invalid_inputs(method, args, kwargs, message, monkeypatch):
    read = AsyncMock()
    monkeypatch.setattr(store, "get_item", read)
    with pytest.raises(ValueError, match=message):
        asyncio.run(method(*args, **kwargs))
    read.assert_not_awaited()


def test_selection_ranks_active_lessons_and_caps_count(documents):
    documents[KEY] = {
        "lessons": [
            {
                "id": str(i),
                "text": "Be precise",
                "created_at": f"2026-01-{i:02}T00:00:00Z",
            }
            for i in range(1, 27)
        ]
    }
    entries = documents[KEY]["lessons"]
    entries[0]["hit_count"] = 2
    entries[1]["hit_count"] = "2"
    entries[-1].update(hit_count=100, status="retired")
    assert [
        lesson["id"] for lesson in asyncio.run(store.lessons_for_agent("oracle", 3))
    ] == ["2", "1", "25"]
    assert (
        len(asyncio.run(store.lessons_for_agent("oracle", None))) == store.DEFAULT_LIMIT
    )
    assert len(asyncio.run(store.lessons_for_agent("oracle", 100))) == store.MAX_LESSONS
    assert asyncio.run(store.lessons_for_agent("oracle", 0)) == []
    assert asyncio.run(store.lessons_for_agent("oracle", -1)) == []


def test_text_and_prompt_size_are_bounded_without_mutating_storage(documents):
    text = "x" * 900
    entries = [
        {"id": str(i), "text": text, "provenance": {"source_outcome_id": "outcome-1"}}
        for i in range(6)
    ]
    documents[KEY] = {"lessons": entries}
    selected = asyncio.run(store.lessons_for_agent("oracle"))
    assert len(selected) == 3
    assert selected[0]["source_outcome_id"] == "outcome-1"
    assert all(
        len(lesson["text"]) == store.MAX_LESSON_CHARS and lesson["text"].endswith("…")
        for lesson in selected
    )
    block = store.format_lessons_block(entries)
    assert block == store.format_lessons_block(selected)
    assert len(block) <= store.MAX_PROMPT_CHARS
    assert entries[0]["text"] == text


@pytest.mark.parametrize("document", [None, "garbage", {}, {"lessons": "garbage"}])
def test_malformed_documents_are_empty(documents, document):
    documents[KEY] = document
    assert asyncio.run(store.list_lessons("oracle")) == []


def test_coerces_legacy_entries(documents):
    documents[KEY] = {
        "lessons": [None, {}, {"id": "good", "text": " do this ", "hit_count": "bad"}]
    }
    [lesson] = asyncio.run(store.list_lessons("oracle"))
    assert lesson["text"] == "do this"
    assert lesson["agent_id"] == "oracle"
    assert lesson["hit_count"] == 0
    assert lesson["status"] == "active"
    assert lesson["retired_at"] is None


def test_failed_lookup_does_not_overwrite_document(monkeypatch, caplog):
    monkeypatch.setattr(
        store, "get_item", AsyncMock(side_effect=UpstreamError("offline"))
    )
    write = AsyncMock()
    monkeypatch.setattr(store, "put_item", write)
    with pytest.raises(UpstreamError, match="offline"):
        asyncio.run(store.add_lesson("oracle", "Check assumptions", evidence="report"))
    write.assert_not_awaited()
    assert asyncio.run(store.lessons_for_agent("oracle")) == []
    assert "offline" in caplog.text


def test_write_transport_error_is_upstream_error(documents, monkeypatch):
    monkeypatch.setattr(
        store, "put_item", AsyncMock(side_effect=httpx.ConnectError("offline"))
    )
    with pytest.raises(UpstreamError, match="failed to save"):
        asyncio.run(store.add_lesson("oracle", "Check assumptions", evidence="report"))


def test_apply_and_inject_lessons(monkeypatch):
    lessons = [{"text": "Check assumptions\nbefore deciding"}]
    block = f"{store.LESSONS_HEADING}\n- Check assumptions before deciding"
    lookup = AsyncMock(return_value=lessons)
    monkeypatch.setattr(store, "lessons_for_agent", lookup)
    assert (
        asyncio.run(store.inject_lessons("oracle", "BASE ", limit=2))
        == f"BASE\n\n{block}"
    )
    lookup.assert_awaited_once_with("oracle", 2)
    assert store.apply_lessons("", lessons) == block
    assert store.apply_lessons(" BASE ", []) == " BASE "
    lookup.return_value = []
    assert asyncio.run(store.inject_lessons("oracle")) == ""


@pytest.mark.parametrize("times_out", [False, True])
def test_injection_fails_open(monkeypatch, caplog, times_out):
    async def lookup(*args):
        if times_out:
            await asyncio.sleep(60)
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(store, "lessons_for_agent", lookup)
    monkeypatch.setattr(store, "PROMPT_LOOKUP_TIMEOUT", 0.01)
    assert asyncio.run(store.inject_lessons("oracle", " BASE ")) == " BASE "
    assert "Could not inject lessons for oracle" in caplog.text
    assert ("TimeoutError" if times_out else "lookup failed") in caplog.text


def test_code_analysis_review_appends_stored_lessons(documents, monkeypatch):
    generate = AsyncMock(return_value="{}")
    monkeypatch.setattr(
        code_analysis, "_load_review_articles", AsyncMock(return_value={})
    )
    monkeypatch.setattr(code_analysis.pythia_client, "generate_text", generate)
    asyncio.run(
        store.add_lesson("code-analyst", "Check assumptions", evidence="report")
    )
    asyncio.run(code_analysis.review_story({"title": "Update dependency"}))
    assert generate.await_args.kwargs["system"] == (
        f"{code_analysis._REVIEW_SYSTEM_PROMPT.rstrip()}\n\n"
        f"{store.LESSONS_HEADING}\n- Check assumptions"
    )


def test_po_keeps_single_argument_without_lessons(documents, monkeypatch):
    generate = AsyncMock(return_value="response")
    monkeypatch.setattr(po, "generate_text", generate)
    assert asyncio.run(po._generate_text_with_lessons("prompt")) == "response"
    generate.assert_awaited_once_with("prompt")

    asyncio.run(
        store.add_lesson("product-owner", "Compare alternatives", evidence="report")
    )
    assert asyncio.run(po._generate_text_with_lessons("prompt")) == "response"
    generate.assert_awaited_with(
        "prompt", system=f"{store.LESSONS_HEADING}\n- Compare alternatives"
    )
