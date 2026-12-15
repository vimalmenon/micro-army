import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import oracle
import oracle_parameters


def _run(coro):
    return asyncio.run(coro)


def _item_response(item):
    r = MagicMock()
    r.status_code = 200
    r.text = ""
    r.json.return_value = {"item": item}
    return r


def _post_echo(*args, **kwargs):
    """Return a response echoing the posted item (mimics Clio's put response)."""
    r = MagicMock()
    r.status_code = 200
    r.text = ""
    r.json.return_value = {"item": kwargs.get("json", {})}
    return r


def test_validate_parameter_proposal_accepts_valid_proposal():
    proposal = {"key": "risk_appetite", "value": "balanced", "kind": "tunable"}

    assert oracle_parameters.validate_parameter_proposal(proposal) is None


def test_validate_parameter_proposal_rejects_invalid_key():
    error = oracle_parameters.validate_parameter_proposal(
        {"key": "Bad-Key", "value": "balanced"}
    )

    assert error == "invalid parameter key: Bad-Key"


def test_validate_parameter_proposal_rejects_invalid_kind():
    error = oracle_parameters.validate_parameter_proposal(
        {"key": "risk_appetite", "value": "balanced", "kind": "invalid"}
    )

    assert error == "invalid parameter kind: invalid"


def test_validate_parameter_proposal_rejects_scope_key():
    error = oracle_parameters.validate_parameter_proposal(
        {"key": "scope_text", "value": "Scope"}
    )

    assert error == "scope parameters are read-only"


def test_validate_parameter_proposal_rejects_long_value():
    error = oracle_parameters.validate_parameter_proposal(
        {"key": "risk_appetite", "value": "x" * 501}
    )

    assert error == "parameter value exceeds 500 characters"


def test_propose_improvements_persists_parameter_and_guideline():
    generated = [
        {
            "type": "new_parameter",
            "key": "risk_appetite",
            "label": "Risk appetite",
            "value": "balanced",
            "description": "A risk preference.",
            "category": "general",
            "priority": 3,
            "kind": "tunable",
            "check": "Check: parameter risk_appetite is present",
            "payoff": "The admin can tune risk appetite.",
        },
        {
            "type": "new_guideline",
            "title": "T",
            "content": "C",
            "category": "general",
            "priority": 3,
        },
    ]
    with (
        patch(
            "oracle.generate_text", new=AsyncMock(return_value=json.dumps(generated))
        ),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_scope_text", new=AsyncMock(return_value="scope")),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
        patch("oracle.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.propose_improvements())

    assert len(result) == 2
    parameter = next(item for item in result if item.get("type") == "new_parameter")
    assert parameter["key"] == "risk_appetite"
    assert parameter["kind"] == "tunable"
    assert parameter["status"] == "pending"
    assert parameter["check"].startswith("Check:")
    assert parameter["payoff"]
    guideline = next(item for item in result if item.get("type") == "new_guideline")
    assert guideline["title"] == "T"


def test_propose_improvements_skips_malformed_parameter():
    generated = [
        {
            "type": "new_parameter",
            "key": "Bad-Key",
            "value": "balanced",
            "kind": "tunable",
            "priority": 3,
        },
        {
            "type": "new_guideline",
            "title": "T",
            "content": "C",
            "category": "general",
            "priority": 3,
        },
    ]
    with (
        patch(
            "oracle.generate_text", new=AsyncMock(return_value=json.dumps(generated))
        ),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_scope_text", new=AsyncMock(return_value="scope")),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
        patch("oracle.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.propose_improvements())

    assert len(result) == 1
    assert result[0]["type"] == "new_guideline"


def test_propose_improvements_skips_parameter_over_cap():
    existing = [{"key": f"p{i}", "read_only": False} for i in range(1, 6)]
    scope_entries = [
        {"key": "scope_text", "read_only": True},
        {"key": "in_scope", "read_only": True},
        {"key": "out_of_scope", "read_only": True},
    ]
    generated = [
        {
            "type": "new_parameter",
            "key": "new_key",
            "value": "balanced",
            "kind": "tunable",
            "priority": 3,
        },
    ]
    with (
        patch(
            "oracle.generate_text", new=AsyncMock(return_value=json.dumps(generated))
        ),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_scope_text", new=AsyncMock(return_value="scope")),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch(
            "oracle.get_parameters",
            new=AsyncMock(return_value=scope_entries + existing),
        ),
        patch("oracle.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.propose_improvements())

    assert result == []


def test_apply_proposal_approves_new_parameter():
    proposal = {
        "app": "oracle-proposals",
        "id": "pr-1",
        "type": "new_parameter",
        "key": "risk_appetite",
        "label": "Risk appetite",
        "value": "balanced",
        "description": "A risk preference.",
        "kind": "tunable",
        "status": "pending",
    }
    setter = AsyncMock()
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle.set_parameter", new=setter),
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_item_response(proposal)
        )
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.apply_proposal("pr-1", True))

    setter.assert_awaited_once()
    setter.assert_awaited_once_with(
        key="risk_appetite",
        label="Risk appetite",
        value="balanced",
        description="A risk preference.",
        kind="tunable",
        updated_by="admin",
    )
    assert result["status"] == "approved"
    assert "app" not in result


def test_apply_proposal_rejects_parameter_value_error():
    proposal = {
        "app": "oracle-proposals",
        "id": "pr-1",
        "type": "new_parameter",
        "key": "risk_appetite",
        "value": "balanced",
        "kind": "tunable",
        "status": "pending",
    }
    setter = AsyncMock(side_effect=ValueError("parameter cap of 8 reached"))
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle.set_parameter", new=setter),
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_item_response(proposal)
        )
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.apply_proposal("pr-1", True))

    assert result["status"] == "rejected"
    assert result["rejection_reason"] == "parameter cap of 8 reached"


def test_propose_improvements_strips_markdown_fence():
    generated = [
        {
            "type": "new_guideline",
            "title": "T",
            "content": "C",
            "category": "general",
            "priority": 3,
        },
    ]
    raw = "```json\n" + json.dumps(generated) + "\n```"
    with (
        patch("oracle.generate_text", new=AsyncMock(return_value=raw)),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_scope_text", new=AsyncMock(return_value="scope")),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
        patch("oracle.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.propose_improvements())

    assert len(result) == 1
    assert result[0]["type"] == "new_guideline"


def test_propose_improvements_invalid_json_returns_empty():
    with (
        patch("oracle.generate_text", new=AsyncMock(return_value="not json")),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_scope_text", new=AsyncMock(return_value="scope")),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
    ):
        result = _run(oracle.propose_improvements())

    assert result == []


def test_propose_improvements_non_list_returns_empty():
    with (
        patch("oracle.generate_text", new=AsyncMock(return_value='{"not": "a list"}')),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_scope_text", new=AsyncMock(return_value="scope")),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
    ):
        result = _run(oracle.propose_improvements())

    assert result == []


def test_propose_improvements_skips_invalid_priority():
    generated = [
        {
            "type": "new_guideline",
            "title": "T",
            "content": "C",
            "category": "general",
            "priority": 9,
        },
    ]
    with (
        patch(
            "oracle.generate_text", new=AsyncMock(return_value=json.dumps(generated))
        ),
        patch("oracle.list_guidelines", new=AsyncMock(return_value=[])),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_scope_text", new=AsyncMock(return_value="scope")),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
        patch("oracle.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.propose_improvements())

    assert result == []


def test_apply_proposal_approves_new_guideline():
    proposal = {
        "app": "oracle-proposals",
        "id": "pr-1",
        "type": "new_guideline",
        "title": "T",
        "content": "C",
        "category": "general",
        "priority": 3,
        "status": "pending",
    }
    wiki_404 = MagicMock()
    wiki_404.status_code = 404
    upsert = AsyncMock(return_value={"id": "gl-x"})
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle.upsert_guideline", new=upsert),
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            side_effect=[_item_response(proposal), wiki_404]
        )
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.apply_proposal("pr-1", True))

    upsert.assert_awaited_once()
    assert result["status"] == "approved"


def test_apply_proposal_rejects_new_parameter_without_setting():
    proposal = {
        "app": "oracle-proposals",
        "id": "pr-1",
        "type": "new_parameter",
        "key": "risk_appetite",
        "value": "balanced",
        "kind": "tunable",
        "status": "pending",
    }
    setter = AsyncMock()
    with (
        patch("oracle.httpx.AsyncClient") as mc,
        patch("oracle.set_parameter", new=setter),
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_item_response(proposal)
        )
        mc.return_value.__aenter__.return_value.post = AsyncMock(side_effect=_post_echo)
        result = _run(oracle.apply_proposal("pr-1", False))

    setter.assert_not_awaited()
    assert result["status"] == "rejected"
