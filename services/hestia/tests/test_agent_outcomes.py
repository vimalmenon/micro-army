import asyncio
from datetime import datetime, timedelta
from hashlib import sha256
from unittest.mock import AsyncMock, patch

import agent_outcomes as store
import pytest
from athena_client import UpstreamError

PATH = "/api/v1/agent-outcomes"


@pytest.fixture
def outcome_docs(monkeypatch):
    docs = {}

    async def put(app, key, **fields):
        docs[app, key] = {"app": app, "id": key, **fields}

    monkeypatch.setattr(
        store, "get_item", AsyncMock(side_effect=lambda app, key: docs.get((app, key)))
    )
    monkeypatch.setattr(store, "put_item", AsyncMock(side_effect=put))
    monkeypatch.setattr(
        store,
        "query_items",
        AsyncMock(
            side_effect=lambda app, **_: [
                doc for (item_app, _), doc in docs.items() if app == item_app
            ]
        ),
    )
    return docs


def test_record_round_trip_and_deduplicate(outcome_docs):
    async def exercise():
        evidence = "x" * 299 + " " + "extra"
        first = await store.record_outcome(
            " oracle ", " decision ", " correct ", evidence
        )
        repeat = await store.record_outcome("oracle", "decision", "correct", "new note")
        assert repeat == first
        store.put_item.assert_awaited_once()
        expected_id = "out_" + sha256(b"oracle|decision|correct").hexdigest()[:16]
        assert first == {
            "id": expected_id,
            "agent_id": "oracle",
            "source": "decision",
            "signal": "correct",
            "timestamp": first["timestamp"],
            "evidence": evidence[:300],
        }
        assert datetime.fromisoformat(first["timestamp"]).utcoffset() == timedelta(0)
        assert outcome_docs["agent-outcomes", "oracle"] == {
            "app": "agent-outcomes",
            "id": "oracle",
            "agent_id": "oracle",
            "outcomes": [first],
            "updated_at": first["timestamp"],
        }

        second = await store.record_outcome("oracle", "decision", "incorrect", " note ")
        third = await store.record_outcome("oracle", "another", "correct")
        fourth = await store.record_outcome("other", "decision", "correct")
        assert second["evidence"] == "note"
        assert len({row["id"] for row in (first, second, third, fourth)}) == 4
        assert await store.list_outcomes(" oracle ") == [third, second, first]
        assert await store.list_outcomes() == [fourth, third, second, first]

    asyncio.run(exercise())


def test_listing_sorts_clamps_and_skips_malformed_documents(outcome_docs):
    example = {
        "agent_id": "oracle",
        "source": "decision",
        "signal": "correct",
        "evidence": None,
    }
    rows = [
        {
            **example,
            "id": str(i),
            "timestamp": (datetime(2026, 1, 1) + timedelta(seconds=i)).isoformat(),
        }
        for i in range(501)
    ]
    outcome_docs["agent-outcomes", "oracle"] = {
        "outcomes": [None, *rows, {**rows[-1], "signal": "invalid"}, {"id": "bad"}]
    }
    outcome_docs["agent-outcomes", "broken"] = {"outcomes": {}}
    outcome_docs["agent-outcomes", "other"] = None

    latest = asyncio.run(store.list_outcomes(limit=0))
    assert latest == [{**rows[-1], "evidence": ""}]
    assert len(asyncio.run(store.list_outcomes(limit=900))) == 500
    assert len(asyncio.run(store.list_outcomes())) == 100
    assert asyncio.run(store.list_outcomes("missing")) == []
    assert asyncio.run(store.list_outcomes("broken")) == []


@pytest.mark.parametrize(
    "args",
    [(" ", "id", "correct"), ("oracle", " ", "correct"), ("oracle", "id", "bad")],
)
def test_record_validates_before_accessing_store(outcome_docs, args):
    with pytest.raises(ValueError):
        asyncio.run(store.record_outcome(*args))
    store.get_item.assert_not_awaited()


@pytest.mark.parametrize("operation", ["get_item", "put_item"])
def test_record_logs_and_swallows_store_failure(outcome_docs, caplog, operation):
    getattr(store, operation).side_effect = RuntimeError("Clio offline")
    assert asyncio.run(store.record_outcome("oracle", "d1", "correct")) is None
    assert (
        "could not record agent outcome oracle/d1/correct: Clio offline" in caplog.text
    )
    assert not outcome_docs
    if operation == "get_item":
        store.put_item.assert_not_awaited()


def test_record_times_out(outcome_docs, monkeypatch, caplog):
    async def slow_read(*args):
        await asyncio.sleep(1)

    monkeypatch.setattr(store, "CAPTURE_TIMEOUT", 0.01)
    store.get_item.side_effect = slow_read
    assert asyncio.run(store.record_outcome("oracle", "d1", "correct")) is None
    store.put_item.assert_not_awaited()
    assert "could not record agent outcome" in caplog.text


def test_listing_distinguishes_invalid_input_and_upstream_failure(outcome_docs):
    with pytest.raises(ValueError, match="agent_id is required"):
        asyncio.run(store.list_outcomes(" "))
    store.get_item.assert_not_awaited()
    for agent_id, read in [(None, store.query_items), ("oracle", store.get_item)]:
        read.side_effect = UpstreamError("Clio offline")
        with pytest.raises(UpstreamError, match="Clio offline"):
            asyncio.run(store.list_outcomes(agent_id))


@pytest.mark.parametrize(
    ("params", "args"),
    [({}, (None, 100)), ({"agent_id": "oracle", "limit": 5}, ("oracle", 5))],
)
def test_admin_list_outcomes(client, admin_headers, params, args):
    item = {
        "id": "out_1",
        "agent_id": "oracle",
        "source": "decision",
        "signal": "correct",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "evidence": "good decision",
    }
    with patch("src.main.list_outcomes", AsyncMock(return_value=[item])) as listing:
        response = client.get(PATH, headers=admin_headers, params=params)
    assert response.status_code == 200
    assert response.json() == {"items": [item], "total": 1}
    listing.assert_awaited_once_with(*args)


@pytest.mark.parametrize(
    ("error", "status"),
    [(ValueError("agent_id is required"), 400), (UpstreamError("Clio offline"), 502)],
)
def test_list_route_maps_errors(client, admin_headers, error, status):
    with patch("src.main.list_outcomes", AsyncMock(side_effect=error)):
        response = client.get(PATH, headers=admin_headers)
    assert response.status_code == status
    assert response.json() == {"detail": str(error)}


def test_list_route_requires_admin(client, non_admin_headers):
    with patch("src.main.list_outcomes", new_callable=AsyncMock) as listing:
        assert client.get(PATH, headers=non_admin_headers).status_code == 403
    listing.assert_not_awaited()
