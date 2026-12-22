import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

import agent_outcomes as outcomes
from athena_client import UpstreamError

BASE = "/api/v1/agent-outcomes"
STAMP = "2026-12-22T10:00:00+00:00"
URL = "https://ci.example.com/run/1"
FIELDS = {
    "agent_id": "quality-analyst",
    "source": "COM-1",
    "signal": "qa_pass",
    "story_id": "COM-1",
    "timestamp": STAMP,
    "evidence": "Tests passed",
}


def test_absolute_links_filters_relative_and_deduplicates():
    assert outcomes.absolute_links(
        ["/relative", "javascript:alert(1)", URL, URL, None, 3]
    ) == [URL]


def test_outcome_id_is_keyed_by_agent_story_and_signal():
    first = outcomes.outcome_id_for("quality-analyst", "COM-1", "qa_pass")
    assert first == outcomes.outcome_id_for("quality-analyst", " COM-1 ", "qa_pass")
    assert first != outcomes.outcome_id_for("quality-analyst", "COM-1", "qa_fail")
    assert first != outcomes.outcome_id_for("product-owner", "COM-1", "qa_pass")
    assert first != outcomes.outcome_id_for("quality-analyst", "COM-2", "qa_pass")


def test_record_filters_links_and_deduplicates(monkeypatch):
    get = AsyncMock(return_value=None)
    put = AsyncMock()
    monkeypatch.setattr(outcomes, "get_item_strict", get)
    monkeypatch.setattr(outcomes, "put_item", put)
    row = asyncio.run(
        outcomes.record_outcome(
            **FIELDS, evidence_url="/local", evidence_links=["/bad", URL, URL]
        )
    )
    assert row["evidence_url"] == URL
    assert row["evidence_links"] == [URL]
    assert row["deduplicated"] is False
    put.assert_awaited_once_with(
        "agent-outcomes",
        row["id"],
        **{
            key: value
            for key, value in row.items()
            if key not in {"id", "deduplicated"}
        },
    )
    get.return_value = row
    existing = asyncio.run(outcomes.record_outcome(**{**FIELDS, "evidence": "Retry"}))
    assert existing == {**row, "deduplicated": True}
    assert put.await_count == 1


def test_record_supports_positional_arguments_and_source_subject(monkeypatch):
    get = AsyncMock(return_value=None)
    put = AsyncMock()
    monkeypatch.setattr(outcomes, "get_item_strict", get)
    monkeypatch.setattr(outcomes, "put_item", put)
    row = asyncio.run(
        outcomes.record_outcome(
            "code-analyst",
            "https://github.com/vimalmenon/web/pull/1",
            "pr_merged",
            timestamp=STAMP,
            evidence="Merged PR",
        )
    )
    assert row["story_id"] is None
    assert row["source"].endswith("/web/pull/1")
    assert row["id"] == outcomes.outcome_id_for(
        "code-analyst", "https://github.com/vimalmenon/web/pull/1", "pr_merged"
    )


def test_invalid_record_does_not_read_store(monkeypatch):
    get = AsyncMock()
    monkeypatch.setattr(outcomes, "get_item_strict", get)
    with pytest.raises(ValidationError):
        asyncio.run(outcomes.record_outcome(**{**FIELDS, "timestamp": "yesterday"}))
    with pytest.raises(ValidationError):
        asyncio.run(outcomes.record_outcome(**{**FIELDS, "evidence": "  "}))
    get.assert_not_awaited()


def test_record_propagates_store_read_failure(monkeypatch):
    monkeypatch.setattr(
        outcomes, "get_item_strict", AsyncMock(side_effect=UpstreamError("down"))
    )
    with pytest.raises(UpstreamError, match="down"):
        asyncio.run(outcomes.record_outcome(**FIELDS))


def test_list_filters_then_sorts_by_instant_and_id_then_limits(monkeypatch):
    prototype = {"id": "base", **FIELDS}
    query = AsyncMock(
        return_value=[
            {**prototype, "id": "b"},
            {**prototype, "id": "c", "timestamp": "2026-12-22T12:59:00+03:00"},
            {**prototype, "id": "a"},
            {
                **prototype,
                "id": "d",
                "agent_id": "oracle",
                "signal": "retro_digest",
            },
        ]
    )
    monkeypatch.setattr(outcomes, "query_items", query)
    result = asyncio.run(outcomes.list_outcomes(agent_id="quality-analyst", limit=2))
    # 12:59+03:00 is 09:59Z, older than the 10:00Z rows; a < b sorts first.
    assert [item.id for item in result] == ["a", "b"]
    query.assert_awaited_once_with("agent-outcomes", strict=True)


def test_list_rejects_limit_and_invalid_clio_item(monkeypatch):
    with pytest.raises(ValueError, match="limit"):
        asyncio.run(outcomes.list_outcomes(limit=0))
    monkeypatch.setattr(
        outcomes, "query_items", AsyncMock(return_value=[{"id": "broken"}])
    )
    with pytest.raises(UpstreamError, match="invalid agent outcome"):
        asyncio.run(outcomes.list_outcomes())


def test_outcome_model_rejects_relative_evidence_links():
    from agent_outcome_models import AgentOutcome

    with pytest.raises(ValidationError):
        AgentOutcome(
            id="x",
            agent_id="quality-analyst",
            source="COM-1",
            signal="qa_pass",
            timestamp=STAMP,
            evidence="ok",
            evidence_links=["/relative"],
        )


@pytest.mark.parametrize("suffix", ["", "/quality-analyst"])
def test_routes_require_admin(client, non_admin_headers, monkeypatch, suffix):
    fetch = AsyncMock()
    monkeypatch.setattr("src.main.list_outcomes", fetch)
    assert client.get(BASE + suffix, headers=non_admin_headers).status_code == 403
    fetch.assert_not_awaited()


@pytest.mark.parametrize("suffix", ["", "/quality-analyst"])
def test_routes_validate_limit_and_return_items(
    client, admin_headers, monkeypatch, suffix
):
    fetch = AsyncMock(return_value=[{"id": "test", **FIELDS}])
    monkeypatch.setattr("src.main.list_outcomes", fetch)
    path = BASE + suffix
    assert (
        client.get(path, headers=admin_headers, params={"limit": 201}).status_code
        == 422
    )
    params = {
        "signal": "qa_pass",
        **({} if suffix else {"agent_id": "quality-analyst"}),
    }
    response = client.get(path, headers=admin_headers, params=params)
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == "test"
    fetch.assert_awaited_once_with(
        agent_id="quality-analyst", signal="qa_pass", limit=50
    )
    fetch.side_effect = UpstreamError("Clio offline")
    assert client.get(path, headers=admin_headers).status_code == 502
