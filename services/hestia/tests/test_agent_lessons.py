import asyncio
import time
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
PROFILE = (KEY[0], "profile:completeautomate")
SHARED = (KEY[0], "shared")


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
            "scope": "role",
            "scope_id": "oracle",
            "profile_id": "",
            "evidence_count": 1,
            "version": 1,
            "updated_at": first["created_at"],
            "approvals": [],
            "history": [
                {
                    "version": 1,
                    "action": "created",
                    "at": first["created_at"],
                    "scope": "role",
                    "scope_id": "oracle",
                }
            ],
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
        assert retired["version"] == 2
        assert retired["updated_at"] == retired["retired_at"]
        assert retired["provenance"] == second["provenance"]
        assert retired["history"] == second["history"] + [
            {
                "version": 2,
                "action": "retired",
                "at": retired["retired_at"],
                "scope": "role",
                "scope_id": "oracle",
                "from_status": "active",
                "to_status": "retired",
                "from_version": 1,
                "to_version": 2,
            }
        ]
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
    _assert_rejected_before_read(method, args, kwargs, message, monkeypatch)


def _assert_rejected_before_read(method, args, kwargs, message, monkeypatch):
    read = AsyncMock()
    monkeypatch.setattr(store, "get_item", read)
    with pytest.raises(ValueError, match=message):
        asyncio.run(method(*args, **kwargs))
    read.assert_not_awaited()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"scope": "team"}, "invalid lesson scope"),
        ({"scope": True}, "invalid lesson scope"),
        ({"scope": "profile"}, "profile_id is required for profile scope"),
        (
            {"scope": "profile", "profile_id": "one", "scope_id": "two"},
            "profile_id and scope_id must match",
        ),
        (
            {"scope": "role", "scope_id": "other"},
            "role scope must use the lesson agent id",
        ),
        ({"profile_id": "one"}, "profile_id is only valid for profile scope"),
        ({"scope": "shared", "scope_id": "one"}, "shared scope must not include"),
        ({"scope": "shared", "profile_id": "one"}, "shared scope must not include"),
        ({"evidence_count": -1}, "evidence_count must be a non-negative integer"),
        ({"evidence_count": True}, "evidence_count must be a non-negative integer"),
        ({"evidence_count": "1"}, "evidence_count must be a non-negative integer"),
    ],
)
def test_invalid_scope_or_evidence_count(kwargs, message, monkeypatch):
    _assert_rejected_before_read(
        store.add_lesson,
        ("oracle", "text"),
        {"evidence": "report", **kwargs},
        message,
        monkeypatch,
    )


def test_scoped_storage_and_precedence(documents):
    async def run():
        profile = await store.add_lesson(
            "elara",
            "Profile lesson",
            scope="profile",
            profile_id="completeautomate",
            evidence="report",
            evidence_count=0,
        )
        role = await store.add_lesson(
            "oracle", "Role lesson", scope="role", scope_id="oracle", evidence="report"
        )
        shared = await store.add_lesson(
            "elara", "Shared lesson", scope="shared", evidence="report"
        )
        assert (
            profile["scope_id"],
            profile["profile_id"],
            profile["evidence_count"],
        ) == ("completeautomate", "completeautomate", 0)
        assert (shared["scope_id"], shared["profile_id"]) == ("", "")
        for key, lesson in ((PROFILE, profile), (KEY, role), (SHARED, shared)):
            assert documents[key]["lessons"] == [lesson]
            assert documents[key]["agent_id"] == key[1]
        assert await store.list_lessons(
            "oracle", scope="profile", scope_id="completeautomate"
        ) == [profile]
        assert await store.list_lessons("oracle", scope="role") == [role]
        assert await store.list_lessons("oracle", scope="shared") == [shared]

        assert store.SCOPE_PRECEDENCE == ("profile", "role", "shared")
        groups = [
            {
                "scope": "profile",
                "scope_id": "completeautomate",
                "rank": 0,
                "items": [profile],
            },
            {"scope": "role", "scope_id": "oracle", "rank": 1, "items": [role]},
            {"scope": "shared", "scope_id": "", "rank": 2, "items": [shared]},
        ]
        precedence = await store.lessons_precedence(
            " oracle ", profile_id=" completeautomate "
        )
        assert precedence == {
            "agent_id": "oracle",
            "profile_id": "completeautomate",
            "precedence": ["profile", "role", "shared"],
            "groups": groups,
            "items": [profile, role, shared],
        }
        assert (await store.lessons_precedence("oracle"))["groups"] == groups[1:]
        assert await store.lessons_for_agent(
            "oracle", profile_id="completeautomate"
        ) == [profile, role, shared]
        assert await store.lessons_for_agent(
            "oracle", 1, profile_id="completeautomate"
        ) == [profile]
        assert await store.lessons_for_agent("oracle") == [role, shared]
        assert await store.lessons_for_agent("other-agent") == [shared]
        assert await store.inject_lessons("oracle", profile_id="completeautomate") == (
            f"{store.LESSONS_HEADING}\n- Profile lesson\n- Role lesson\n- Shared lesson"
        )
        await store.retire_lesson("elara", profile["id"], profile_id="completeautomate")
        precedence = await store.lessons_precedence(
            "oracle", profile_id="completeautomate"
        )
        assert precedence["groups"][0]["items"] == []
        assert precedence["items"] == [role, shared]

    asyncio.run(run())


def test_precedence_fails_soft_per_scope(documents, monkeypatch, caplog):
    async def run():
        shared = await store.add_lesson(
            "elara", "Share this", scope="shared", evidence="report"
        )
        read = store.get_item

        async def get_item(app, key):
            if key == "oracle":
                raise UpstreamError("offline")
            return await read(app, key)

        monkeypatch.setattr(store, "get_item", get_item)
        assert await store.lessons_for_agent("oracle") == [shared]
        assert "Could not load lessons for oracle: offline" in caplog.text

    asyncio.run(run())


@pytest.mark.parametrize(
    ("approval", "message"),
    [
        ({}, "requires an explicit approval record"),
        ({"approved_by": "Elara"}, "requires approval by Vimal"),
        (
            {"approved_by": "Elara", "delegated_by": "Someone else"},
            "requires approval by Vimal",
        ),
    ],
)
def test_promotion_rejects_unapproved_without_writes(
    documents, monkeypatch, approval, message
):
    async def run():
        role = await store.add_lesson("oracle", "Promote this", evidence="report")
        await store.add_lesson(
            "elara", "Already shared", scope="shared", evidence="report"
        )
        snapshot = deepcopy(documents)
        write = AsyncMock()
        monkeypatch.setattr(store, "put_item", write)
        with pytest.raises(store.ApprovalRequiredError, match=message):
            await store.promote_lesson("oracle", role["id"], approval=approval)
        write.assert_not_awaited()
        assert documents == snapshot

    asyncio.run(run())


def test_move_write_failure_preserves_history(documents, monkeypatch):
    async def run():
        original = await store.add_lesson("oracle", "Move this", evidence="report")
        put_item = store.put_item

        async def reject_source_write(app, key, **fields):
            if key == "oracle":
                raise UpstreamError("source write failed")
            await put_item(app, key, **fields)

        monkeypatch.setattr(store, "put_item", reject_source_write)
        with pytest.raises(UpstreamError, match="source write failed"):
            await store.promote_lesson("oracle", original["id"], approved_by="Vimal")
        assert documents[KEY]["lessons"] == [original]
        [promoted] = documents[SHARED]["lessons"]
        assert promoted["history"][:-1] == original["history"]
        assert promoted["history"][-1]["action"] == "promoted"

        with pytest.raises(UpstreamError, match="already exists in the destination"):
            await store.promote_lesson("oracle", original["id"], approved_by="Vimal")
        assert documents[SHARED]["lessons"] == [promoted]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("scope", "kwargs", "approver", "delegator", "role"),
    [
        ("role", {"approved_by": "Vimal", "note": "Approved"}, "Vimal", "", "owner"),
        (
            "profile",
            {
                "profile_id": "completeautomate",
                "approval": {
                    "approver": "Elara",
                    "delegated_by": "  vImAl   MeNoN ",
                    "note": "Approved",
                    "approved_at": "2026-01-02T00:00:00+00:00",
                },
            },
            "Elara",
            "vImAl   MeNoN",
            "delegate",
        ),
    ],
)
def test_promotion_persists_approval_and_history(
    documents, scope, kwargs, approver, delegator, role
):
    async def run():
        before = await store.add_lesson(
            "oracle",
            "Promote this",
            scope=scope,
            profile_id=kwargs.get("profile_id", ""),
            source_outcome_id="outcome-1",
            evidence="report",
            evidence_count=3,
        )
        lesson = await store.promote_lesson("oracle", before["id"], **kwargs)
        [approval] = lesson["approvals"]
        assert len(approval["id"]) == 12 and int(approval["id"], 16) >= 0
        assert approval == {
            "id": approval["id"],
            "approved_by": approver,
            "role": role,
            "delegated_by": delegator,
            "note": "Approved",
            "approved_at": kwargs.get("approval", {}).get(
                "approved_at", approval["approved_at"]
            ),
        }
        assert (
            datetime.fromisoformat(approval["approved_at"]).utcoffset().total_seconds()
            == 0
        )
        assert (lesson["scope"], lesson["scope_id"], lesson["profile_id"]) == (
            "shared",
            "",
            "",
        )
        assert lesson["version"] == 2
        assert lesson["provenance"] == before["provenance"]
        assert lesson["evidence_count"] == 3
        assert lesson["history"] == before["history"] + [
            {
                "action": "promoted",
                "at": lesson["updated_at"],
                "version": 2,
                "scope": "shared",
                "scope_id": "",
                "from_scope": scope,
                "from_scope_id": before["scope_id"],
                "to_scope": "shared",
                "to_scope_id": "",
                "from_version": 1,
                "to_version": 2,
                "approval": approval,
            }
        ]
        assert documents[PROFILE if scope == "profile" else KEY]["lessons"] == []
        assert documents[SHARED]["lessons"] == [lesson]
        assert await store.list_lessons("other-agent", scope="shared") == [lesson]

        with pytest.raises(ValueError, match="only profile or role lessons"):
            await store.promote_lesson("oracle", before["id"], approved_by="Vimal")
        with pytest.raises(store.AgentLessonNotFoundError):
            await store.promote_lesson("oracle", "missing", approved_by="Vimal")

    asyncio.run(run())


@pytest.mark.parametrize("scope", ["role", "profile"])
def test_demote_promoted_lesson_without_losing_history(documents, scope):
    async def run():
        before = await store.add_lesson(
            "oracle", "Move this", evidence="report", evidence_count=2
        )
        promoted = await store.promote_lesson(
            "oracle", before["id"], approved_by="Vimal"
        )
        profile_id = "completeautomate" if scope == "profile" else ""
        demoted = await store.demote_lesson(
            "oracle",
            before["id"],
            scope=scope,
            profile_id=profile_id,
            reason="Narrow the audience",
        )
        assert demoted["version"] == 3
        assert demoted["history"] == promoted["history"] + [
            {
                "action": "demoted",
                "at": demoted["updated_at"],
                "version": 3,
                "scope": scope,
                "scope_id": profile_id or "oracle",
                "from_scope": "shared",
                "from_scope_id": "",
                "to_scope": scope,
                "to_scope_id": profile_id or "oracle",
                "from_version": 2,
                "to_version": 3,
                "reason": "Narrow the audience",
            }
        ]
        assert demoted["approvals"] == promoted["approvals"]
        assert demoted["provenance"] == before["provenance"]
        assert demoted["evidence_count"] == 2
        assert demoted["profile_id"] == profile_id
        assert documents[SHARED]["lessons"] == []
        if scope == "profile":
            assert documents[PROFILE]["lessons"] == [demoted]
            role = await store.demote_lesson(
                "oracle", before["id"], scope="role", source_profile_id=profile_id
            )
            assert role["version"] == 4
            assert role["history"][:-1] == demoted["history"]
            assert documents[PROFILE]["lessons"] == []
        else:
            role = demoted
        assert documents[KEY]["lessons"] == [role]

    asyncio.run(run())


def test_demote_rejects_invalid_transitions(documents):
    async def run():
        role = await store.add_lesson("oracle", "Stay here", evidence="report")
        shared = await store.add_lesson(
            "oracle", "Stay shared", scope="shared", evidence="report"
        )
        snapshot = deepcopy(documents)
        with pytest.raises(ValueError, match="demotion must lower scope precedence"):
            await store.demote_lesson(
                "oracle", role["id"], scope="profile", profile_id="completeautomate"
            )
        with pytest.raises(ValueError, match="demotion target must be role or profile"):
            await store.demote_lesson("oracle", role["id"], scope="shared")
        with pytest.raises(ValueError, match="profile_id is required"):
            await store.demote_lesson("oracle", shared["id"], scope="profile")
        with pytest.raises(store.AgentLessonNotFoundError):
            await store.demote_lesson("oracle", "missing", scope="role")
        assert documents == snapshot

    asyncio.run(run())


def test_retire_promoted_lesson_is_idempotent(documents, monkeypatch):
    async def run():
        before = await store.add_lesson("oracle", "Retire this", evidence="report")
        promoted = await store.promote_lesson(
            "oracle", before["id"], approved_by="Vimal"
        )
        retired = await store.retire_lesson("oracle", before["id"])
        assert retired["version"] == 3
        assert retired["history"][:-1] == promoted["history"]
        assert retired["history"][-1]["action"] == "retired"
        assert retired["approvals"] == promoted["approvals"]
        assert retired["provenance"] == before["provenance"]
        assert documents[SHARED]["lessons"] == [retired]
        assert await store.lessons_for_agent("other-agent") == []
        write = AsyncMock()
        monkeypatch.setattr(store, "put_item", write)
        assert await store.retire_lesson("oracle", before["id"]) == retired
        write.assert_not_awaited()

    asyncio.run(run())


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
        "lessons": [
            None,
            {},
            {"id": "good", "text": " do this ", "hit_count": "bad"},
            {
                "id": "provenance",
                "text": "Backfill creation",
                "agent_id": "original-agent",
                "created_at": "2026-01-01T00:00:00Z",
                "source_outcome_id": "outcome-1",
            },
        ]
    }
    [with_provenance, lesson] = asyncio.run(store.list_lessons("oracle"))
    assert lesson["text"] == "do this"
    assert lesson["agent_id"] == "oracle"
    assert lesson["hit_count"] == 0
    assert lesson["status"] == "active"
    assert lesson["retired_at"] is None
    assert (lesson["scope"], lesson["scope_id"], lesson["profile_id"]) == (
        "role",
        "oracle",
        "",
    )
    assert (lesson["evidence_count"], lesson["version"], lesson["updated_at"]) == (
        0,
        1,
        "",
    )
    assert lesson["history"] == lesson["approvals"] == []
    assert with_provenance["evidence_count"] == 1
    assert with_provenance["agent_id"] == "original-agent"
    assert with_provenance["updated_at"] == with_provenance["created_at"]
    assert with_provenance["history"] == [
        {
            "scope": "role",
            "scope_id": "original-agent",
            "version": 1,
            "at": with_provenance["created_at"],
            "action": "created",
        }
    ]


def test_coerces_scoped_entries_and_clio_numbers(documents):
    documents[PROFILE] = {
        "lessons": [
            {
                "id": "profile-lesson",
                "text": "Profile lesson",
                "agent_id": "elara",
                "evidence_count": "4",
                "version": "2",
                "history": [
                    {
                        "version": "2",
                        "action": "promoted",
                        "from_version": "1",
                        "to_version": "2",
                    }
                ],
            }
        ]
    }
    documents[SHARED] = {
        "lessons": [
            {"id": "shared-lesson", "text": "Shared lesson", "agent_id": "elara"}
        ]
    }
    [profile, shared] = asyncio.run(
        store.lessons_for_agent("oracle", profile_id="completeautomate")
    )
    assert (profile["scope"], profile["scope_id"], profile["profile_id"]) == (
        "profile",
        "completeautomate",
        "completeautomate",
    )
    assert (shared["scope"], shared["scope_id"], shared["profile_id"]) == (
        "shared",
        "",
        "",
    )
    assert profile["agent_id"] == shared["agent_id"] == "elara"
    assert (profile["evidence_count"], profile["version"]) == (4, 2)
    assert profile["history"] == [
        {"version": 2, "action": "promoted", "from_version": 1, "to_version": 2}
    ]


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
    lookup.reset_mock()
    assert (
        asyncio.run(store.inject_lessons("oracle", profile_id="completeautomate"))
        == block
    )
    lookup.assert_awaited_once_with(
        "oracle", store.DEFAULT_LIMIT, profile_id="completeautomate"
    )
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


def test_prompt_lookup_timeout_stays_tight_after_pg_cutover(monkeypatch):
    """COM-30: local PG removed cross-region latency, so keep the 0.5s budget."""
    import config

    monkeypatch.delenv("PROMPT_LOOKUP_TIMEOUT_SECONDS", raising=False)
    assert store.PROMPT_LOOKUP_TIMEOUT == 0.5
    assert config.Settings().prompt_lookup_timeout == 0.5

    monkeypatch.setenv("PROMPT_LOOKUP_TIMEOUT_SECONDS", "2")
    assert config.Settings().prompt_lookup_timeout == 2.0


def test_inject_lessons_completes_under_budget_with_local_pg_latency(
    monkeypatch, caplog
):
    """COM-30: a local-PG-paced lessons lookup finishes well within 0.5s."""

    async def local_pg_lookup(agent_id, limit, **kwargs):
        await asyncio.sleep(0.02)  # same-cluster PostgreSQL paced response
        return [
            {
                "id": "lesson-1",
                "text": "Prefer local PostgreSQL lessons lookup",
                "scope": "role",
                "scope_id": agent_id,
            }
        ]

    monkeypatch.setattr(store, "lessons_for_agent", local_pg_lookup)
    start = time.perf_counter()
    result = asyncio.run(store.inject_lessons("feature-classifier", "BASE"))
    elapsed = time.perf_counter() - start

    assert "Prefer local PostgreSQL lessons lookup" in result
    assert elapsed < store.PROMPT_LOOKUP_TIMEOUT
    assert "TimeoutError" not in caplog.text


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
