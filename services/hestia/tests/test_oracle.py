import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from oracle import (
    flag_decision,
    list_decisions,
    list_guidelines,
    query_oracle,
    upsert_guideline,
)


def _run(coro):
    return asyncio.run(coro)


def _scan_response(items):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"items": items}
    return r


def test_list_guidelines_strips_app_and_sorts():
    items = [
        {"app": "oracle-guidelines", "id": "g1", "title": "B", "priority": 5},
        {"app": "oracle-guidelines", "id": "g2", "title": "A", "priority": 1},
    ]
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=_scan_response(items))
        result = _run(list_guidelines())
    assert [g["id"] for g in result] == ["g2", "g1"]
    assert all("app" not in g for g in result)


def test_upsert_guideline_new_generates_id():
    put_resp = MagicMock()
    put_resp.status_code = 200
    put_resp.json.return_value = {
        "item": {"app": "oracle-guidelines", "id": "gl-x", "title": "T", "content": "C", "created_at": "now", "updated_at": "now"}
    }
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=put_resp)
        result = _run(upsert_guideline({"title": "T", "content": "C"}))
    assert result["id"].startswith("gl-")
    assert "app" not in result


def test_query_oracle_no_guidelines():
    empty = MagicMock()
    empty.status_code = 200
    empty.json.return_value = {"items": []}
    put_resp = MagicMock()
    put_resp.status_code = 200
    put_resp.json.return_value = {"item": {"id": "dc-x", "decision": "No guidelines configured yet."}}
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=[empty, put_resp])
        result = _run(query_oracle("what now?"))
    assert result["decision"] == "No guidelines configured yet."


def test_query_oracle_parses_json():
    scan = MagicMock()
    scan.status_code = 200
    scan.json.return_value = {"items": [{"id": "g1", "title": "T", "content": "C", "priority": 1}]}
    put_resp = MagicMock()
    put_resp.status_code = 200
    put_resp.json.return_value = {"item": {"id": "dc-y", "decision": "go", "rationale": "because", "guidelines_used": ["g1"]}}
    raw = '{"decision": "go", "rationale": "because", "guideline_ids": ["g1"]}'
    with patch("oracle.httpx.AsyncClient") as mc, patch("oracle.generate_text", new=AsyncMock(return_value=raw)):
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=[scan, put_resp])
        result = _run(query_oracle("q"))
    assert result["decision"] == "go"
    assert result["guidelines_used"] == ["g1"]


def test_flag_decision_sets_correct():
    get_resp = MagicMock()
    get_resp.status_code = 200
    get_resp.json.return_value = {"item": {"id": "dc-1", "decision": "x", "correct": None}}
    put_resp = MagicMock()
    put_resp.status_code = 200
    put_resp.json.return_value = {"item": {"id": "dc-1", "decision": "x", "correct": True, "feedback_notes": ["bad"]}}
    with patch("oracle.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=get_resp)
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=put_resp)
        result = _run(flag_decision("dc-1", True, "bad"))
    assert result["correct"] is True
    assert result["feedback_notes"] == ["bad"]
