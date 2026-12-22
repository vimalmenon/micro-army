import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import agent_lessons_digest as digest
import pytest
from agent_lessons import AGENT_LESSONS_APP
from athena_client import UpstreamError
from config import settings


def _outcome(outcome_id, agent_id="oracle", evidence="outcome evidence"):
    return SimpleNamespace(
        id=outcome_id,
        agent_id=agent_id,
        source="source-1",
        signal="accepted",
        story_id="COM-1",
        timestamp="2026-12-22T10:00:00+00:00",
        evidence=evidence,
        details={},
    )


def _lesson(lesson_id, text, agent_id="oracle"):
    return {
        "id": lesson_id,
        "agent_id": agent_id,
        "text": text,
        "source_outcome_id": "old-outcome",
        "evidence": "old evidence",
        "provenance": {
            "source_outcome_id": "old-outcome",
            "evidence": "old evidence",
        },
        "created_at": "2026-12-01T00:00:00+00:00",
        "hit_count": 0,
        "status": "active",
        "retired_at": None,
        "scope": "role",
        "scope_id": agent_id,
        "profile_id": "",
        "evidence_count": 1,
        "version": 1,
        "updated_at": "2026-12-01T00:00:00+00:00",
        "approvals": [],
        "history": [
            {
                "version": 1,
                "action": "created",
                "at": "2026-12-01T00:00:00+00:00",
                "scope": "role",
                "scope_id": agent_id,
            }
        ],
    }


@pytest.fixture
def store(monkeypatch):
    docs = {}

    async def get(app, key):
        return deepcopy(docs.get((app, key)))

    async def put(app, key, **fields):
        docs[(app, key)] = {"app": app, "id": key, **deepcopy(fields)}

    monkeypatch.setattr(digest, "get_item", get)
    monkeypatch.setattr(digest, "put_item", put)
    return docs


def _model_lessons(entries):
    return AsyncMock(return_value=json.dumps(entries))


def test_digest_adds_bounded_deduped_lessons_with_provenance_and_versions(
    store, monkeypatch
):
    agent = "oracle"
    existing = _lesson("l-old", "Check  assumptions!")
    store[(AGENT_LESSONS_APP, agent)] = {
        "app": AGENT_LESSONS_APP,
        "id": agent,
        "agent_id": agent,
        "lessons": [existing],
    }
    outcomes = [_outcome("o1"), _outcome("o2", evidence="second outcome")]
    monkeypatch.setattr(digest, "list_outcomes", AsyncMock(return_value=outcomes))
    long_text = "X" * 700
    generate = _model_lessons(
        [
            {
                "text": "Check assumptions",
                "source_outcome_id": "o1",
                "evidence": "dup existing",
            },
            {
                "text": "Verify rollout steps",
                "source_outcome_id": "o1",
                "evidence": "Good evidence",
            },
            {"text": "Verify rollout steps!", "source_outcome_id": "o1"},
            {"text": "No provenance lesson", "evidence": "none"},
            {
                "text": "Do not hallucinate ids",
                "source_outcome_id": "unknown",
                "evidence": "bad id",
            },
            {
                "text": "Nested provenance lesson",
                "provenance": {"source_outcome_id": "o2", "evidence": "nested"},
            },
            {"text": long_text, "source_outcome_id": "o2"},
        ]
    )
    monkeypatch.setattr(digest, "generate_text", generate)

    result = asyncio.run(
        digest.digest_lessons_for_agent(agent, max_lessons=3, dry_run=False)
    )

    assert result["changed"] is True
    assert result["version"] == 1
    assert result["outcomes"] == 2
    assert result["generated"] == 7
    assert len(result["added"]) == 3
    assert len(result["skipped_duplicates"]) == 2
    assert len(result["rejected_no_provenance"]) == 2
    assert result["skipped_cap"] == 0
    texts = [lesson["text"] for lesson in result["added"]]
    assert "Verify rollout steps" in texts
    assert "Nested provenance lesson" in texts
    long_lesson = next(
        lesson for lesson in result["added"] if lesson["text"].startswith("XXX")
    )
    assert len(long_lesson["text"]) == 500
    assert long_lesson["source_outcome_id"] == "o2"
    assert long_lesson["provenance"]["source_outcome_id"] == "o2"
    assert long_lesson["provenance"]["evidence"]
    assert long_lesson["scope"] == "role"
    assert long_lesson["scope_id"] == agent
    assert long_lesson["history"][0]["source"] == "digest"

    doc = store[(AGENT_LESSONS_APP, agent)]
    assert [lesson["id"] for lesson in doc["lessons"]][0] == "l-old"
    assert len(doc["lessons"]) == 4
    sets = store[(digest.LESSON_SETS_APP, agent)]
    assert sets["current_version"] == 1
    assert len(sets["versions"]) == 1
    version = sets["versions"][0]
    assert version["previous_version"] == 0
    assert version["outcome_ids"] == ["o1", "o2"]
    assert [lesson["id"] for lesson in version["previous_lessons"]] == ["l-old"]
    assert len(version["lessons"]) == 4

    # Second digest creates a new version that points at the previous set.
    monkeypatch.setattr(
        digest, "list_outcomes", AsyncMock(return_value=[_outcome("o3")])
    )
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons(
            [
                {
                    "text": "Third lesson",
                    "source_outcome_id": "o3",
                    "evidence": "third evidence",
                }
            ]
        ),
    )
    second = asyncio.run(
        digest.digest_lessons_for_agent(agent, max_lessons=1, dry_run=False)
    )
    assert second["version"] == 2
    assert second["changed"] is True
    sets = store[(digest.LESSON_SETS_APP, agent)]
    assert [item["version"] for item in sets["versions"]] == [1, 2]
    assert sets["versions"][1]["previous_version"] == 1
    assert sets["versions"][1]["outcome_ids"] == ["o3"]
    assert len(sets["versions"][1]["previous_lessons"]) == 4

    history = asyncio.run(digest.list_lesson_sets(agent))
    assert history["current_version"] == 2
    assert len(history["versions"]) == 2


def test_digest_respects_max_lessons_and_total_cap(store, monkeypatch):
    agent = "oracle"
    existing = [_lesson(f"l-{i}", f"existing lesson {i}") for i in range(19)]
    store[(AGENT_LESSONS_APP, agent)] = {"lessons": existing}
    monkeypatch.setattr(
        digest, "list_outcomes", AsyncMock(return_value=[_outcome("o1")])
    )
    generate = _model_lessons(
        [{"text": f"new lesson {i}", "source_outcome_id": "o1"} for i in range(6)]
    )
    monkeypatch.setattr(digest, "generate_text", generate)

    result = asyncio.run(digest.digest_lessons_for_agent(agent, max_lessons=10))

    assert result["changed"] is True
    assert len(result["added"]) == 1
    assert result["skipped_cap"] == 5
    assert len(store[(AGENT_LESSONS_APP, agent)]["lessons"]) == 20

    # max_lessons=0 generates nothing.
    store[(AGENT_LESSONS_APP, agent)] = {"lessons": []}
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons([{"text": "x", "source_outcome_id": "o1"}]),
    )
    zero = asyncio.run(digest.digest_lessons_for_agent(agent, max_lessons=0))
    assert zero["changed"] is False
    assert zero["added"] == []
    assert zero["skipped_cap"] == 1


def test_digest_validation_and_no_outcomes(store, monkeypatch):
    generate = AsyncMock()
    monkeypatch.setattr(digest, "generate_text", generate)
    with pytest.raises(ValueError, match="agent_id"):
        asyncio.run(digest.digest_lessons_for_agent("   "))
    with pytest.raises(ValueError, match="max_lessons"):
        asyncio.run(digest.digest_lessons_for_agent("oracle", max_lessons=True))
    with pytest.raises(ValueError, match="dry_run"):
        asyncio.run(digest.digest_lessons_for_agent("oracle", dry_run="yes"))

    monkeypatch.setattr(digest, "list_outcomes", AsyncMock(return_value=[]))
    result = asyncio.run(digest.digest_lessons_for_agent("oracle"))
    assert result["changed"] is False
    assert result["error"] is None
    assert result["skipped_reason"] == "no recent outcomes"
    generate.assert_not_awaited()
    assert store == {}


def test_digest_dry_run_prints_changes_without_writes(store, monkeypatch, capsys):
    monkeypatch.setattr(
        digest, "list_outcomes", AsyncMock(return_value=[_outcome("o1")])
    )
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons(
            [
                {
                    "text": "Dry run lesson",
                    "source_outcome_id": "o1",
                    "evidence": "dry evidence",
                }
            ]
        ),
    )
    put = AsyncMock()
    monkeypatch.setattr(digest, "put_item", put)

    result = asyncio.run(digest.digest_lessons_for_agent("oracle", dry_run=True))

    assert result["dry_run"] is True
    assert result["changed"] is False
    assert len(result["would_add"]) == 1
    assert result["added"] == []
    out = capsys.readouterr().out
    assert "would add 1 lesson(s)" in out
    assert "Dry run lesson" in out
    put.assert_not_awaited()
    assert store == {}


def test_digest_fails_soft_on_model_errors_and_invalid_json(store, monkeypatch, caplog):
    agent = "oracle"
    original = _lesson("l-old", "Keep me")
    store[(AGENT_LESSONS_APP, agent)] = {"lessons": [deepcopy(original)]}
    monkeypatch.setattr(
        digest, "list_outcomes", AsyncMock(return_value=[_outcome("o1")])
    )
    put = AsyncMock()
    monkeypatch.setattr(digest, "put_item", put)

    for generate in (
        AsyncMock(side_effect=RuntimeError("model offline")),
        AsyncMock(return_value="not json"),
        AsyncMock(return_value=json.dumps({"lessons": "not-a-list"})),
    ):
        caplog.clear()
        monkeypatch.setattr(digest, "generate_text", generate)
        result = asyncio.run(digest.digest_lessons_for_agent(agent))
        assert result["changed"] is False
        assert result["error"].startswith("lesson generation failed")
        assert "agent lessons digest failed for oracle" in caplog.text
        assert store[(AGENT_LESSONS_APP, agent)]["lessons"] == [original]
        put.assert_not_awaited()


def test_digest_fails_soft_on_outcome_read_and_store_writes(store, monkeypatch, caplog):
    monkeypatch.setattr(
        digest,
        "list_outcomes",
        AsyncMock(side_effect=UpstreamError("outcomes down")),
    )
    failed = asyncio.run(digest.digest_lessons_for_agent("oracle"))
    assert failed["changed"] is False
    assert failed["error"] == "outcome read failed"
    assert "agent lessons digest failed for oracle" in caplog.text

    agent = "oracle"
    original = _lesson("l-old", "Keep me")
    store[(AGENT_LESSONS_APP, agent)] = {"lessons": [deepcopy(original)]}
    monkeypatch.setattr(
        digest, "list_outcomes", AsyncMock(return_value=[_outcome("o1")])
    )
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons([{"text": "New lesson", "source_outcome_id": "o1"}]),
    )
    real_put = digest.put_item

    async def fail_sets(app, key, **fields):
        if app == digest.LESSON_SETS_APP:
            raise RuntimeError("clio down")
        await real_put(app, key, **fields)

    monkeypatch.setattr(digest, "put_item", fail_sets)
    caplog.clear()
    result = asyncio.run(digest.digest_lessons_for_agent(agent))
    assert result["changed"] is False
    assert result["error"].startswith("lesson save failed")
    assert "agent lessons digest failed for oracle" in caplog.text
    assert [
        lesson["id"] for lesson in store[(AGENT_LESSONS_APP, agent)]["lessons"]
    ] == ["l-old"]

    async def fail_lessons(app, key, **fields):
        raise RuntimeError("clio down")

    monkeypatch.setattr(digest, "put_item", fail_lessons)
    result = asyncio.run(digest.digest_lessons_for_agent(agent))
    assert result["changed"] is False
    assert [
        lesson["id"] for lesson in store[(AGENT_LESSONS_APP, agent)]["lessons"]
    ] == ["l-old"]


def test_rollback_restores_previous_sets_and_dry_run(store, monkeypatch, capsys):
    agent = "oracle"
    original = _lesson("l-old", "Original")
    store[(AGENT_LESSONS_APP, agent)] = {"lessons": [original]}
    monkeypatch.setattr(
        digest, "list_outcomes", AsyncMock(return_value=[_outcome("o1")])
    )
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons([{"text": "First added", "source_outcome_id": "o1"}]),
    )
    asyncio.run(digest.digest_lessons_for_agent(agent))
    monkeypatch.setattr(
        digest, "list_outcomes", AsyncMock(return_value=[_outcome("o2")])
    )
    monkeypatch.setattr(
        digest,
        "generate_text",
        _model_lessons([{"text": "Second added", "source_outcome_id": "o2"}]),
    )
    second = asyncio.run(digest.digest_lessons_for_agent(agent))
    assert second["version"] == 2

    dry = asyncio.run(digest.rollback_lessons(agent, dry_run=True))
    assert dry["dry_run"] is True
    assert dry["changed"] is False
    assert dry["to_version"] == 1
    assert [lesson["id"] for lesson in dry["would_restore"]][0] == "l-old"
    assert "would restore lesson set version 1" in capsys.readouterr().out
    assert len(store[(AGENT_LESSONS_APP, agent)]["lessons"]) == 3

    rolled = asyncio.run(digest.rollback_lessons(agent))
    assert rolled["changed"] is True
    assert rolled["from_version"] == 2
    assert rolled["to_version"] == 1
    assert [
        lesson["text"] for lesson in store[(AGENT_LESSONS_APP, agent)]["lessons"]
    ] == [
        "Original",
        "First added",
    ]
    sets = store[(digest.LESSON_SETS_APP, agent)]
    assert sets["current_version"] == 1
    assert sets["rollbacks"][-1]["from_version"] == 2
    assert sets["rollbacks"][-1]["to_version"] == 1

    restored_baseline = asyncio.run(digest.rollback_lessons(agent))
    assert restored_baseline["to_version"] == 0
    assert [
        lesson["text"] for lesson in store[(AGENT_LESSONS_APP, agent)]["lessons"]
    ] == ["Original"]

    explicit = asyncio.run(digest.rollback_lessons(agent, version=2))
    assert explicit["to_version"] == 2
    assert len(store[(AGENT_LESSONS_APP, agent)]["lessons"]) == 3

    with pytest.raises(digest.LessonSetNotFoundError, match="version 99 not found"):
        asyncio.run(digest.rollback_lessons(agent, version=99))
    with pytest.raises(digest.LessonSetNotFoundError, match="no lesson sets"):
        asyncio.run(digest.rollback_lessons("missing-agent"))


def test_run_lessons_digests_per_agent_and_auto_discovery(store, monkeypatch):
    async def fake_list(agent_id=None, limit=50):
        if agent_id is None:
            return [
                _outcome("o1", agent_id="oracle"),
                _outcome("o2", agent_id="code-analyst"),
            ]
        return [_outcome(f"o-{agent_id}", agent_id=agent_id)]

    monkeypatch.setattr(digest, "list_outcomes", AsyncMock(side_effect=fake_list))
    monkeypatch.setattr(
        digest,
        "generate_text",
        AsyncMock(
            return_value=json.dumps(
                [{"text": "General lesson", "source_outcome_id": "AUTO"}]
            )
        ),
    )

    # Generate valid provenance dynamically per agent via side effect.
    async def generate(prompt, system=""):
        outcome_ids = []
        if '"outcome_id": "o-oracle"' in prompt:
            outcome_ids = ["o-oracle"]
        elif '"outcome_id": "o-code-analyst"' in prompt:
            outcome_ids = ["o-code-analyst"]
        elif '"outcome_id": "o1"' in prompt:
            outcome_ids = ["o1"]
        elif '"outcome_id": "o2"' in prompt:
            outcome_ids = ["o2"]
        return json.dumps(
            [
                {
                    "text": f"Lesson for {outcome_ids[0] if outcome_ids else 'none'}",
                    "source_outcome_id": outcome_ids[0] if outcome_ids else "x",
                }
            ]
        )

    monkeypatch.setattr(digest, "generate_text", generate)
    summary = asyncio.run(digest.run_lessons_digests())
    assert summary["processed"] == 2
    assert summary["changed"] == 2
    assert [item["agent_id"] for item in summary["agents"]] == [
        "code-analyst",
        "oracle",
    ]
    assert len(store[(AGENT_LESSONS_APP, "code-analyst")]["lessons"]) == 1

    # Explicit agents: one agent fails to list outcomes, the other still runs.
    async def explicit_list(agent_id=None, limit=50):
        if agent_id == "broken":
            raise UpstreamError("down")
        return [_outcome("o-x", agent_id=agent_id)]

    monkeypatch.setattr(digest, "list_outcomes", AsyncMock(side_effect=explicit_list))
    monkeypatch.setattr(
        digest,
        "generate_text",
        AsyncMock(
            return_value=json.dumps(
                [{"text": "Another lesson", "source_outcome_id": "o-x"}]
            )
        ),
    )
    summary = asyncio.run(digest.run_lessons_digests(["broken", "good"]))
    assert summary["processed"] == 2
    assert summary["changed"] == 1
    assert summary["agents"][0]["error"] == "outcome read failed"
    assert summary["agents"][1]["changed"] is True

    with pytest.raises(ValueError, match="agents"):
        asyncio.run(digest.run_lessons_digests("oracle"))


def test_digest_routes(client, admin_headers, monkeypatch):
    with patch(
        "src.main.digest_lessons_for_agent",
        AsyncMock(return_value={"agent_id": "oracle", "changed": True}),
    ) as run:
        response = client.post(
            "/api/v1/agent-lessons/oracle/digest",
            headers=admin_headers,
            params={"max_lessons": 2, "dry_run": True},
        )
    assert response.status_code == 200
    assert response.json()["changed"] is True
    run.assert_awaited_once_with("oracle", max_lessons=2, dry_run=True)

    with patch(
        "src.main.rollback_lessons",
        AsyncMock(return_value={"agent_id": "oracle", "changed": True}),
    ) as rollback:
        response = client.post(
            "/api/v1/agent-lessons/oracle/rollback",
            headers=admin_headers,
            json={"version": 1},
        )
    assert response.status_code == 200
    rollback.assert_awaited_once_with("oracle", version=1, dry_run=False)

    with patch(
        "src.main.rollback_lessons",
        AsyncMock(side_effect=digest.LessonSetNotFoundError("no set")),
    ):
        response = client.post(
            "/api/v1/agent-lessons/oracle/rollback",
            headers=admin_headers,
            json={},
        )
    assert response.status_code == 404

    with patch(
        "src.main.list_lesson_sets",
        AsyncMock(return_value={"agent_id": "oracle", "versions": []}),
    ):
        response = client.get(
            "/api/v1/agent-lessons/oracle/sets", headers=admin_headers
        )
    assert response.status_code == 200
    assert response.json()["versions"] == []

    monkeypatch.setattr(settings, "api_key", "internal-secret")
    with patch(
        "src.main.run_lessons_digests",
        AsyncMock(return_value={"processed": 1, "agents": []}),
    ) as run_all:
        response = client.post(
            "/api/v1/internal/agent-lessons/digest",
            headers={"X-API-Key": "internal-secret"},
            json={"dry_run": True},
        )
    assert response.status_code == 200
    run_all.assert_awaited_once_with(None, max_lessons=3, dry_run=True)
