import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import oracle
import oracle_parameters
import pytest
import scope_audit


def _item_response(item):
    r = MagicMock()
    r.status_code = 200
    r.text = ""
    r.json.return_value = {"item": item}
    return r


def _post_echo(*args, **kwargs):
    r = MagicMock()
    r.status_code = 200
    r.text = ""
    r.json.return_value = {"item": kwargs.get("json", {})}
    return r


def test_delete_parameter_rejects_scope_mirrored_key():
    with pytest.raises(ValueError, match="read-only"):
        asyncio.run(oracle_parameters.delete_parameter("scope_text"))


def test_delete_parameter_rejects_seeded_tunable():
    with pytest.raises(ValueError, match="seeded tunable"):
        asyncio.run(oracle_parameters.delete_parameter("risk_appetite"))


def test_delete_parameter_rejects_missing_parameter():
    with patch("oracle_parameters.get_item", new=AsyncMock(return_value=None)):
        with pytest.raises(ValueError, match="not found"):
            asyncio.run(oracle_parameters.delete_parameter("zzz"))


def test_delete_parameter_succeeds():
    response = MagicMock()
    response.status_code = 200
    response.text = ""
    client = MagicMock()
    client.delete = AsyncMock(return_value=response)
    async_client = MagicMock()
    async_client.__aenter__ = AsyncMock(return_value=client)

    with (
        patch(
            "oracle_parameters.get_item",
            new=AsyncMock(return_value={"key": "zzz"}),
        ),
        patch("oracle_parameters.httpx.AsyncClient", return_value=async_client),
    ):
        result = asyncio.run(oracle_parameters.delete_parameter("zzz"))

    assert result == {
        "key": "zzz",
        "deleted": True,
        "updated_by": "oracle-review",
    }


def test_parameter_review_fingerprint_is_deterministic_and_sensitive():
    parameters = [{"key": "risk_appetite", "value": "balanced"}]
    decisions = [{"question": "Should we ship?"}]

    first = oracle._parameter_review_fingerprint(parameters, decisions)
    second = oracle._parameter_review_fingerprint(parameters, decisions)

    assert first == second
    assert first != oracle._parameter_review_fingerprint(
        [{"key": "risk_appetite", "value": "conservative"}], decisions
    )
    assert first != oracle._parameter_review_fingerprint(
        parameters, [{"question": "Should we defer?"}]
    )


def test_run_parameter_review_suppresses_no_op():
    parameters = [{"key": "risk_appetite", "value": "balanced"}]
    decisions = []
    fingerprint = oracle._parameter_review_fingerprint(parameters, decisions)
    record = AsyncMock()

    with (
        patch("oracle.get_parameters", new=AsyncMock(return_value=parameters)),
        patch("oracle.list_decisions", new=AsyncMock(return_value=decisions)),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch(
            "oracle.get_item", new=AsyncMock(return_value={"fingerprint": fingerprint})
        ),
        patch("oracle.record_parameter_review", new=record),
    ):
        result = asyncio.run(oracle.run_parameter_review())

    assert result["proposals_emitted"] == 0
    assert result["no_op"] is True
    record.assert_awaited_once()
    assert record.call_args.kwargs["no_op"] is True


def test_run_parameter_review_emits_delete_parameter_proposal():
    parameters = [
        {"key": "risk_appetite", "value": "balanced"},
        {"key": "zzz", "value": "x", "read_only": False},
    ]
    put_item = AsyncMock()
    record = AsyncMock()

    async def get_item(app, key):
        if app == oracle.REVIEWS_APP:
            return None
        if app == oracle_parameters.PARAMETERS_APP and key == "zzz":
            return {"key": "zzz"}
        raise AssertionError(f"unexpected lookup: {app}, {key}")

    with (
        patch("oracle.get_parameters", new=AsyncMock(return_value=parameters)),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch(
            "oracle._generate_review_proposals",
            new=AsyncMock(
                return_value=[
                    {"type": "delete_parameter", "key": "zzz", "reason": "unused"}
                ]
            ),
        ),
        patch("oracle.get_item", new=AsyncMock(side_effect=get_item)),
        patch("oracle.put_item", new=put_item),
        patch("oracle.record_parameter_review", new=record),
    ):
        result = asyncio.run(oracle.run_parameter_review())

    assert result["proposals_emitted"] == 1
    assert result["no_op"] is False
    assert any(
        call.kwargs.get("type") == "delete_parameter"
        for call in put_item.call_args_list
    )


def test_run_parameter_review_rejects_delete_of_seeded_tunable():
    parameters = [{"key": "risk_appetite", "value": "balanced"}]
    put_item = AsyncMock()

    async def get_item(app, key):
        if app == oracle.REVIEWS_APP:
            return None
        raise AssertionError(f"unexpected lookup: {app}, {key}")

    with (
        patch("oracle.get_parameters", new=AsyncMock(return_value=parameters)),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch(
            "oracle._generate_review_proposals",
            new=AsyncMock(
                return_value=[
                    {
                        "type": "delete_parameter",
                        "key": "risk_appetite",
                        "reason": "unused",
                    }
                ]
            ),
        ),
        patch("oracle.get_item", new=AsyncMock(side_effect=get_item)),
        patch("oracle.put_item", new=put_item),
        patch("oracle.record_parameter_review", new=AsyncMock()),
    ):
        result = asyncio.run(oracle.run_parameter_review())

    assert result["proposals_emitted"] == 0
    assert not any(
        call.kwargs.get("type") == "delete_parameter"
        for call in put_item.call_args_list
    )


def test_run_parameter_review_fails_soft_on_llm_error():
    put_item = AsyncMock()

    with (
        patch(
            "oracle.get_parameters",
            new=AsyncMock(return_value=[{"key": "risk_appetite", "value": "balanced"}]),
        ),
        patch("oracle.list_decisions", new=AsyncMock(return_value=[])),
        patch("oracle.get_knowledge_context", new=AsyncMock(return_value="")),
        patch(
            "oracle._generate_review_proposals",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ),
        patch("oracle.get_item", new=AsyncMock(return_value=None)),
        patch("oracle.put_item", new=put_item),
        patch("oracle.record_parameter_review", new=AsyncMock()),
    ):
        result = asyncio.run(oracle.run_parameter_review())

    assert result["proposals_emitted"] == 0


def test_apply_proposal_approves_delete_parameter():
    proposal = {
        "app": "oracle-proposals",
        "id": "pr-1",
        "type": "delete_parameter",
        "key": "zzz",
        "status": "pending",
    }
    delete_parameter = AsyncMock()
    client = MagicMock()
    client.get = AsyncMock(return_value=_item_response(proposal))
    client.post = AsyncMock(side_effect=_post_echo)
    async_client = MagicMock()
    async_client.__aenter__ = AsyncMock(return_value=client)

    with (
        patch("oracle.delete_parameter", new=delete_parameter),
        patch("oracle.httpx.AsyncClient", return_value=async_client),
    ):
        result = asyncio.run(oracle.apply_proposal("pr-1", True))

    assert result["status"] == "approved"
    delete_parameter.assert_awaited_once_with("zzz", updated_by="oracle-review")


def test_apply_proposal_rejects_delete_when_parameter_is_gone():
    proposal = {
        "app": "oracle-proposals",
        "id": "pr-1",
        "type": "delete_parameter",
        "key": "zzz",
        "status": "pending",
    }
    delete_parameter = AsyncMock(side_effect=ValueError("parameter not found: zzz"))
    client = MagicMock()
    client.get = AsyncMock(return_value=_item_response(proposal))
    client.post = AsyncMock(side_effect=_post_echo)
    async_client = MagicMock()
    async_client.__aenter__ = AsyncMock(return_value=client)

    with (
        patch("oracle.delete_parameter", new=delete_parameter),
        patch("oracle.httpx.AsyncClient", return_value=async_client),
    ):
        result = asyncio.run(oracle.apply_proposal("pr-1", True))

    assert result["status"] == "rejected"
    assert "not found" in result["rejection_reason"]


def test_record_parameter_review_persists_review_audit():
    put_item = AsyncMock()

    with patch("scope_audit.put_item", new=put_item):
        result = asyncio.run(
            scope_audit.record_parameter_review(
                actor="oracle-review",
                no_op=True,
                fingerprint="fp",
                proposals=[],
            )
        )

    put_item.assert_awaited_once()
    assert result["action"] == "review"
    assert result["no_op"] is True
