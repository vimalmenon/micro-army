import asyncio
import json
from unittest.mock import AsyncMock, patch

import oracle
import oracle_parameters


def test_generate_review_proposals_returns_parsed_list():
    proposals = [{"type": "delete_parameter", "key": "zzz", "reason": "unused"}]

    with patch(
        "oracle.generate_text",
        new=AsyncMock(return_value=json.dumps(proposals)),
    ):
        result = asyncio.run(oracle._generate_review_proposals([], [], ""))

    assert result == proposals


def test_generate_review_proposals_strips_json_fence():
    proposals = [{"type": "delete_parameter", "key": "zzz", "reason": "unused"}]

    with patch(
        "oracle.generate_text",
        new=AsyncMock(return_value=f"```json\n{json.dumps(proposals)}\n```"),
    ):
        result = asyncio.run(oracle._generate_review_proposals([], [], ""))

    assert result == proposals


def test_generate_review_proposals_returns_empty_for_invalid_json():
    with patch(
        "oracle.generate_text",
        new=AsyncMock(return_value="not json"),
    ):
        result = asyncio.run(oracle._generate_review_proposals([], [], ""))

    assert result == []


def test_generate_review_proposals_returns_empty_for_non_list_json():
    with patch(
        "oracle.generate_text",
        new=AsyncMock(return_value='{"not":"a list"}'),
    ):
        result = asyncio.run(oracle._generate_review_proposals([], [], ""))

    assert result == []


def test_persist_review_proposal_new_parameter():
    put_item = AsyncMock()

    with (
        patch("oracle.get_item", new=AsyncMock()),
        patch("oracle.get_parameters", new=AsyncMock(return_value=[])),
        patch("oracle.put_item", new=put_item),
    ):
        result = asyncio.run(
            oracle._persist_review_proposal(
                {
                    "type": "new_parameter",
                    "key": "new_key",
                    "label": "L",
                    "value": "v",
                    "description": "d",
                    "kind": "tunable",
                    "reason": "needed",
                }
            )
        )

    assert result["type"] == "new_parameter"
    assert result["key"] == "new_key"
    put_item.assert_awaited_once()


def test_persist_review_proposal_new_parameter_rejects_cap():
    parameters = [{"key": f"p{i}", "read_only": False} for i in range(1, 6)]

    with patch(
        "oracle.get_parameters",
        new=AsyncMock(return_value=parameters),
    ):
        result = asyncio.run(
            oracle._persist_review_proposal(
                {
                    "type": "new_parameter",
                    "key": "new_key",
                    "reason": "x",
                    "value": "v",
                }
            )
        )

    assert result is None


def test_persist_review_proposal_update_parameter():
    put_item = AsyncMock()

    with patch("oracle.put_item", new=put_item):
        result = asyncio.run(
            oracle._persist_review_proposal(
                {
                    "type": "update_parameter",
                    "key": "risk_appetite",
                    "label": "L",
                    "value": "aggressive",
                    "description": "d",
                    "kind": "tunable",
                    "reason": "tune",
                }
            )
        )

    assert result["type"] == "update_parameter"


def test_persist_review_proposal_rejects_empty_reason():
    result = asyncio.run(
        oracle._persist_review_proposal(
            {"type": "delete_parameter", "key": "zzz", "reason": "  "}
        )
    )

    assert result is None


def test_persist_review_proposal_rejects_unknown_type():
    with patch("oracle.put_item", new=AsyncMock()):
        result = asyncio.run(
            oracle._persist_review_proposal({"type": "bogus", "reason": "x"})
        )

    assert result is None
