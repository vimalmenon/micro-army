import asyncio
from unittest.mock import AsyncMock, patch

from actions import execute_action
from rag import suggest_actions


class TestExecuteAction:
    def test_restart_deployment_uses_patch(self):
        request = AsyncMock(return_value=(200, {}))

        with patch("actions._request", new=request):
            result = asyncio.run(execute_action("restart_deployment", "hestia"))

        assert result["success"] is True
        assert "restarted deployment hestia" in result["message"]
        assert request.await_args.args[0] == "PATCH"

    def test_rejects_unsupported_action_without_api_call(self):
        request = AsyncMock()

        with patch("actions._request", new=request):
            result = asyncio.run(execute_action("bad_type", "x"))

        assert result["success"] is False
        request.assert_not_awaited()


class TestSuggestActions:
    def test_parses_json_array(self):
        with patch(
            "rag.generate_text",
            new=AsyncMock(
                return_value='[{"type":"restart_deployment","target":"pythia-api"}]'
            ),
        ):
            result = asyncio.run(suggest_actions("Pythia is unhealthy", "Restart it"))

        assert result == [{"type": "restart_deployment", "target": "pythia-api"}]

    def test_malformed_reply_returns_empty_list(self):
        with patch("rag.generate_text", new=AsyncMock(return_value="not json")):
            assert asyncio.run(suggest_actions("question", "answer")) == []
